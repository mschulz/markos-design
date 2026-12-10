"""Explicit role-per-process lifecycle: the synthetic fixtures or the production profile."""

import asyncio
import base64
import contextlib
import json
import logging
import os
import signal
from collections.abc import Mapping
from contextlib import AsyncExitStack, suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from markos_runtime.api.schema import EXPECTED_MIGRATIONS
from markos_runtime.control.api_config import SyntheticBillApiConfig, SyntheticGovernanceApiConfig
from markos_runtime.control.conversation import ConversationWorker
from markos_runtime.control.store import ControlStore
from markos_runtime.control_lifecycle.config import ControlServiceConfig
from markos_runtime.control_lifecycle.issuer import RemoteFixtureIssuer
from markos_runtime.control_lifecycle.production import (
    ProductionBillApiConfig,
    ProductionServiceConfig,
    production_dsn,
)
from markos_runtime.lifecycle.health import HealthServer, HealthState
from markos_runtime.lifecycle.service import FatalServiceError, isolated_dsn, secret
from markos_runtime.store.database import DurableStore, StorageError
from markos_runtime.tools.transport import FixtureConnection, FixtureTransport
from markos_runtime.tools.worker import GovernedConversationWorker
from markos_runtime.transport.broker import BrokerSession, endpoint
from markos_runtime.transport.consumer import Consumer
from markos_runtime.transport.management import TopologyAudit
from markos_runtime.transport.publisher import Publisher

Config = ControlServiceConfig | ProductionServiceConfig

# The mail pass runs outside the 12-second loop limit, inside its own lease with a margin.
MAIL_PASS_SECONDS = 100


async def mail_pass(
    health: HealthState, access: Any, store: Any, objects: Any, alerts: Any = None
) -> None:
    """One mail pass under its own time limit. Liveness is touched while it runs.

    A pass that finished work checks in as OK. A failed pass checks in as failed.
    """
    from markos_runtime.mail.worker import log_pass_failure, run_once

    async def beat() -> None:
        while True:
            await asyncio.sleep(5)
            health.touch()

    beating = asyncio.create_task(beat())
    try:
        async with asyncio.timeout(MAIL_PASS_SECONDS):
            result = await run_once(access, store, objects)
    except Exception as error:
        code = log_pass_failure(error)
        if alerts is not None:
            alerts.failed(code)
            await asyncio.to_thread(alerts.flush, False)
        raise
    finally:
        beating.cancel()
    if alerts is not None and result.worked:
        await asyncio.to_thread(alerts.flush)


class ControlService:
    def __init__(self, config: Config, environ: Mapping[str, str]) -> None:
        self.config, self.environ = config, environ
        self.production = isinstance(config, ProductionServiceConfig)
        self.stop = asyncio.Event()
        self.health = HealthState()
        self.epoch: UUID | None = None
        self.instance = uuid4()
        self.http: Any = None
        self.hard_stop: asyncio.TimerHandle | None = None

    def request_stop(self) -> None:
        if self.stop.is_set():
            return
        self.health.draining = True
        self.health.ready = False
        self.stop.set()
        if self.http is not None:
            self.http.should_exit = True
        self.hard_stop = asyncio.get_running_loop().call_later(
            self.config.shutdown_seconds, os._exit, 1
        )

    async def pause(self, seconds: float) -> None:
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self.stop.wait()

    def database(self, ref: str) -> str:
        """The DSN behind a secret ref, refused unless it is the profile's own database."""
        cfg = self.config
        dsn = secret(self.environ, ref)
        if isinstance(cfg, ProductionServiceConfig):
            production_dsn(dsn, cfg.database_host, cfg.database_ca_file)
        else:
            isolated_dsn(dsn, ("markos_test_", "markos_m1g"))
        return dsn

    def google(self) -> tuple[Any, Any, str]:
        """TLS trust, endpoints and signing-key URL: real Google, or the fixture Google."""
        import ssl

        from markos_runtime.api.mail_alerts import GOOGLE_KEYS_URL
        from markos_runtime.mail.google import GOOGLE, GoogleEndpoints

        cfg = self.config
        if isinstance(cfg, ProductionServiceConfig):
            return ssl.create_default_context(), GOOGLE, GOOGLE_KEYS_URL
        trust = ssl.create_default_context(cafile=cfg.ca_file)
        return (
            trust,
            GoogleEndpoints.at(cfg.google_endpoint),
            cfg.google_endpoint + "/oauth2/v3/certs",
        )

    def alerts(self, stack: AsyncExitStack) -> Any:
        """The Healthchecks.io check for this process, or None when alerts are off."""
        cfg = self.config
        if not isinstance(cfg, ProductionServiceConfig) or cfg.alerts_slug is None:
            return None
        from markos_runtime.alerts import Alerts
        from markos_runtime.knowledge.objects import STORE_FAILURE_HOOKS

        alerts = Alerts(secret(self.environ, cfg.alerts_key_secret_ref), cfg.alerts_slug)
        stack.callback(alerts.close)
        if cfg.component == "gateway":
            STORE_FAILURE_HOOKS.append(alerts.failed)
            stack.callback(STORE_FAILURE_HOOKS.remove, alerts.failed)
        return alerts

    def bill_store(self, stack: AsyncExitStack) -> Any:
        """Where bill originals go: Spaces in production, else the fixture folder or none."""
        cfg = self.config
        if isinstance(cfg, ProductionServiceConfig):
            from markos_runtime.knowledge.spaces import MirroredObjects, SpacesObjects

            assert cfg.spaces is not None
            access = secret(self.environ, cfg.spaces.access_key_ref)
            key = secret(self.environ, cfg.spaces.secret_key_ref)
            spaces = SpacesObjects(
                cfg.spaces.endpoint, cfg.spaces.region, cfg.spaces.bucket, access, key
            )
            stack.callback(spaces.http.close)
            backup = cfg.spaces.backup
            if backup is None:
                return spaces
            copy = SpacesObjects(backup.endpoint, backup.region, backup.bucket, access, key)
            stack.callback(copy.http.close)
            return MirroredObjects(spaces, copy)
        if cfg.bill_objects_path is None:
            return None
        from markos_runtime.knowledge.objects import BillObjects

        return BillObjects(Path(cfg.bill_objects_path))

    async def probe(self, store: Any) -> UUID:
        if isinstance(store, DurableStore):
            ident = await store.identity()
            if (ident.service_id, ident.owner_id, ident.domain) != (
                self.config.service_id,
                self.config.owner_id,
                self.config.domain,
            ):
                raise FatalServiceError("fixed runtime identity mismatch")
            async with store._transaction() as conn:
                row = await (
                    await conn.execute(
                        "SELECT markos_control.runtime_process_probe(%s) AS epoch",
                        (Jsonb(EXPECTED_MIGRATIONS),),
                    )
                ).fetchone()
            assert row is not None
            epoch = UUID(str(row["epoch"]))
        else:
            row = await store._call(
                "process_probe",
                Jsonb(EXPECTED_MIGRATIONS),
            )
            epoch = UUID(row["epoch"])
        if self.epoch is not None and self.epoch != epoch:
            raise RuntimeError("restored generation requires new process")
        self.epoch = epoch
        return epoch

    async def http_server(self, app: Any, port: int, *, lifespan: bool = False) -> None:
        import uvicorn  # type: ignore[import-not-found]

        class ControlledServer(uvicorn.Server):  # type: ignore[misc]
            @contextlib.contextmanager
            def capture_signals(self) -> Any:
                yield

        self.http = ControlledServer(
            uvicorn.Config(
                app,
                host=self.config.listen_host,
                port=port,
                ssl_certfile=self.config.certificate_file,
                ssl_keyfile=self.config.private_key_file,
                proxy_headers=False,
                access_log=False,
                log_config=None,
                lifespan="on" if lifespan else "off",
                limit_concurrency=48,
                timeout_graceful_shutdown=10,
                timeout_keep_alive=2,
            )
        )
        await self.http.serve()

    async def fixtures(self) -> None:
        async with AsyncExitStack() as stack:
            await self._fixtures(stack)

    async def _fixtures(self, stack: AsyncExitStack) -> None:
        cfg, env = self.config, self.environ
        if cfg.component == "issuer":
            from markos_runtime.api.identity import SecretCodec
            from markos_runtime.control_lifecycle.issuer import (
                IssuerStore,
                StoredIssuer,
                issuer_app,
            )

            dsn = self.database(cfg.database_secret_ref)
            try:
                codec = SecretCodec(
                    base64.urlsafe_b64decode(secret(env, cfg.issuer_state_key_secret_ref))
                )
            except ValueError:
                raise FatalServiceError("explicit issuer state key required") from None
            issuer_store = await stack.enter_async_context(IssuerStore.connect(dsn))
            google_signin = None
            if cfg.google_signin_subjects is not None:
                from markos_runtime.api.mail_alerts import GoogleKeys
                from markos_runtime.control_lifecycle.google_signin import (
                    CALLBACK_PATH,
                    GoogleSignIn,
                )
                from markos_runtime.mail.google import OAuthClient, google_http

                trust, endpoints, keys_url = self.google()
                http = google_http(trust)
                stack.push_async_callback(http.aclose)
                google_signin = GoogleSignIn(
                    OAuthClient(
                        str(cfg.google_client_id), secret(env, cfg.google_client_secret_ref)
                    ),
                    http,
                    endpoints,
                    GoogleKeys(keys_url, trust),
                    cfg.api_origin + CALLBACK_PATH,
                    cfg.google_signin_subjects,
                )
            # Production has no fixture accounts: Google sign-in is the only way in.
            seed = None if isinstance(cfg, ProductionServiceConfig) else Path(cfg.fixture_seed_file)
            issuer = StoredIssuer(issuer_store, codec, seed, google=google_signin)
            await issuer.start()
            tokens = [
                secret(env, x)
                for x in (
                    cfg.issuer_api_secret_ref,
                    cfg.issuer_worker_secret_ref,
                    cfg.issuer_admin_secret_ref,
                )
            ]
            if len(set(tokens)) != 3 or any(len(x) != 43 for x in tokens):
                raise FatalServiceError("separate fixture scopes required")
            app = issuer_app(issuer, cfg.issuer_endpoint, *tokens)
            port = urlsplit(cfg.issuer_endpoint).port
        elif cfg.component == "google":
            assert isinstance(cfg, ControlServiceConfig)
            from markos_runtime.api.mail_alerts import ALERT_PATH
            from markos_runtime.api.mail_connect import CALLBACK_PATH
            from markos_runtime.control_lifecycle.google_fixture import google_app
            from markos_runtime.control_lifecycle.google_signin import (
                CALLBACK_PATH as SIGNIN_PATH,
            )

            app = google_app(
                cfg.google_endpoint,
                cfg.google_client_id,
                secret(env, cfg.google_client_secret_ref),
                cfg.api_origin + CALLBACK_PATH,
                cfg.api_origin + ALERT_PATH,
                cfg.push_account,
                secret(env, cfg.google_admin_secret_ref),
                signin_redirect_uri=cfg.api_origin + SIGNIN_PATH,
            )
            port = urlsplit(cfg.google_endpoint).port
        else:
            assert isinstance(cfg, ControlServiceConfig)
            from markos_runtime.control_lifecycle.mcp_fixture import mcp_app

            app = mcp_app(
                Path(cfg.fixture_state_file),
                cfg.owner_id,
                cfg.domain,
                cfg.tool_endpoint,
                secret(env, cfg.tool_secret_ref),
                secret(env, cfg.fixture_admin_secret_ref),
            )
            port = urlsplit(cfg.tool_endpoint).port
        task = asyncio.create_task(
            self.http_server(app, int(port or 0), lifespan=cfg.component == "mcp")
        )
        try:
            while not self.stop.is_set() and not task.done():
                self.health.touch()
                self.health.ready = bool(self.http and self.http.started)
                await self.pause(0.2)
            if task.done() and not self.stop.is_set():
                await task
                raise RuntimeError("fixture process exited")
        finally:
            if self.http:
                self.http.should_exit = True
            await asyncio.wait_for(task, 12)

    async def session(self) -> None:
        cfg, env = self.config, self.environ
        dsn = self.database(cfg.database_secret_ref)
        async with AsyncExitStack() as stack:
            store: Any
            if cfg.component == "gateway":
                store = await stack.enter_async_context(ControlStore.connect(dsn))
            elif cfg.component == "mail":
                from markos_runtime.mail.store import MailStore

                store = await stack.enter_async_context(MailStore.connect(dsn, max_connections=2))
            else:
                store = await stack.enter_async_context(
                    DurableStore.connect(dsn, max_connections=2)
                )
            await self.probe(store)
            self.health.reconnects += 1
            issuer = None
            consumer = None
            publisher = None
            worker = None
            plain_worker = None
            mail_access = None
            mail_objects = None
            server_task = None
            google = None
            alerts = self.alerts(stack)
            if cfg.mail_enabled:
                from markos_runtime.mail.google import OAuthClient, google_http

                trust, endpoints, keys_url = self.google()
                http = google_http(trust)
                stack.push_async_callback(http.aclose)
                oauth = OAuthClient(
                    str(cfg.google_client_id), secret(env, cfg.google_client_secret_ref)
                )
                google = (oauth, http, endpoints)
            if cfg.component in {"gateway", "worker"}:
                issuer = RemoteFixtureIssuer(
                    cfg.issuer_endpoint,
                    Path(cfg.ca_file),
                    secret(
                        env,
                        cfg.issuer_api_secret_ref
                        if cfg.component == "gateway"
                        else cfg.issuer_worker_secret_ref,
                    ),
                    production=self.production,
                )
            if cfg.component == "gateway":
                from markos_runtime.api.application import create_app

                key = base64.urlsafe_b64decode(secret(env, cfg.session_key_secret_ref))
                routes = {
                    "schema_version": 1,
                    "api_origin": cfg.api_origin,
                    "conversation_profile": "deterministic-conversation-v1",
                    "web_profile": "synthetic-web-cli-v1",
                    "governance_profile": "synthetic-governance-v1",
                }
                objects = self.bill_store(stack)
                profile: SyntheticGovernanceApiConfig
                if self.production:
                    profile = ProductionBillApiConfig.model_validate(
                        {
                            **routes,
                            "bill_profile": "bill-text-v1",
                            "production_profile": "control-process-production-v1",
                            "plan_review_enabled": cfg.plan_review_enabled,
                        }
                    )
                elif objects is not None:
                    profile = SyntheticBillApiConfig.model_validate(
                        {
                            **routes,
                            "bill_profile": "bill-text-v1",
                            "plan_review_enabled": cfg.plan_review_enabled,
                        }
                    )
                else:
                    profile = SyntheticGovernanceApiConfig.model_validate(routes)
                mail_connect = mail_alerts = None
                if google is not None:
                    from markos_runtime.api.mail_alerts import (
                        ALERT_PATH,
                        GoogleKeys,
                        MailAlerts,
                        PushIdentity,
                    )
                    from markos_runtime.api.mail_connect import MailConnect
                    from markos_runtime.mail.google import GoogleConsent
                    from markos_runtime.mail.store import MailStore

                    mail_dsn = self.database(cfg.mail_database_secret_ref)
                    mail_store = await stack.enter_async_context(
                        MailStore.connect(mail_dsn, max_connections=2)
                    )
                    public = base64.urlsafe_b64decode(str(cfg.mail_worker_public_key))
                    mail_connect = MailConnect(GoogleConsent(*google), public)
                    mail_alerts = MailAlerts(
                        PushIdentity(cfg.api_origin + ALERT_PATH, str(cfg.push_account)),
                        GoogleKeys(keys_url, trust),
                        mail_store,
                    )
                app = create_app(
                    profile,
                    store,
                    issuer,  # type: ignore[arg-type]
                    session_key=key,
                    confirm_synthetic=not self.production,
                    confirm_production=self.production,
                    bill_objects=objects,
                    mail_alerts=mail_alerts,
                    mail_connect=mail_connect,
                    # Production signs in only with Google.
                    google_signin=cfg.google_signin
                    if isinstance(cfg, ControlServiceConfig)
                    else True,
                )
                port = (
                    cfg.gateway_port
                    if isinstance(cfg, ProductionServiceConfig)
                    else urlsplit(cfg.api_origin).port
                )
                server_task = asyncio.create_task(self.http_server(app, int(port or 0)))
            elif cfg.component == "worker" and self.production:
                # Tools stay off in production: conversations only, no tool transport.
                plain_worker = ConversationWorker(
                    store,
                    issuer,  # type: ignore[arg-type]
                    confirm_production=True,
                    timeout_seconds=cfg.work_seconds,
                )
            elif cfg.component == "worker":
                assert isinstance(cfg, ControlServiceConfig)
                transport = FixtureTransport(
                    FixtureConnection(
                        cfg.tool_endpoint,
                        cfg.owner_id,
                        cfg.domain,
                        Path(cfg.ca_file),
                        secret(env, cfg.tool_secret_ref),
                    ),
                    confirm_synthetic=True,
                )
                plain_worker = ConversationWorker(
                    store,
                    issuer,  # type: ignore[arg-type]
                    confirm_synthetic=True,
                    timeout_seconds=cfg.work_seconds,
                )
                worker = GovernedConversationWorker(
                    store,
                    issuer,
                    transport=transport,
                    confirm_synthetic=True,
                    timeout_seconds=cfg.work_seconds,
                )
            elif cfg.component == "mail" and google is not None:
                from markos_runtime.mail.google import GoogleGmailAccess
                from markos_runtime.mail.sealing import TokenKey

                key = base64.urlsafe_b64decode(secret(env, cfg.mail_token_key_secret_ref))
                oauth, http, endpoints = google
                mail_access = GoogleGmailAccess(
                    oauth, TokenKey(key), str(cfg.pubsub_topic), http, endpoints
                )
                mail_objects = self.bill_store(stack)
            elif cfg.component in {"publisher", "completion-publisher", "consumer", "activity"}:
                raw = secret(env, cfg.broker_secret_ref)
                target = endpoint(raw)
                if target.scheme != "amqps" or (
                    # Production uses the private broker on the Compose network.
                    target.host != "rabbitmq"
                    if self.production
                    else target.host not in {"127.0.0.1", "localhost", "rabbitmq"}
                    or not target.path[1:].startswith("markos-test")
                ):
                    raise FatalServiceError("owned TLS broker required")
                # Production trusts only the private CA for the broker, never the system store.
                trust = None
                if self.production:
                    import ssl

                    trust = ssl.create_default_context(cafile=cfg.ca_file)
                broker = await stack.enter_async_context(BrokerSession.connect(raw, trust=trust))
                if cfg.component in {"publisher", "completion-publisher"}:
                    audit = TopologyAudit(
                        cfg.audit_url,
                        secret(env, cfg.audit_user_secret_ref),
                        secret(env, cfg.audit_password_secret_ref),
                        broker.vhost,
                        trust,
                    )
                    publisher = Publisher(
                        broker, await broker.channel(publisher=True), store, audit
                    )
                else:
                    producer = (
                        "control-test-agent" if cfg.component == "activity" else "control-gateway"
                    )
                    consumer = Consumer(broker, store, {producer: cfg.broker_publisher_user})
                    await consumer.start()
                    stack.push_async_callback(consumer.stop)
            try:
                while not self.stop.is_set():
                    async with asyncio.timeout(12):
                        epoch = await self.probe(store)
                        if issuer:
                            await issuer.remote("health", {})
                        if cfg.component == "gateway":
                            if server_task and server_task.done():
                                await server_task
                                raise RuntimeError("gateway process exited")
                            self.health.ready = bool(self.http and self.http.started)
                            if alerts is not None:
                                await asyncio.to_thread(alerts.flush, self.health.ready)
                        else:
                            if publisher:
                                if not broker.connection.connected.is_set():
                                    raise StorageError("broker unavailable")
                                await publisher.publish_once()
                            # Production has no tool worker, only the plain conversation worker.
                            handled = worker is not None and await worker.run_once()
                            if not handled and plain_worker:
                                await plain_worker.run_once()
                            if consumer and not consumer.ready.is_set():
                                raise StorageError("broker unavailable")
                            role = (
                                "worker"
                                if cfg.component in {"worker", "mail"}
                                else "publisher"
                                if cfg.component in {"publisher", "completion-publisher"}
                                else "consumer"
                            )
                            await store.heartbeat(
                                component=role,
                                instance_id=self.instance,
                                epoch=epoch,
                                status="ready",
                            )
                            self.health.ready = True
                        self.health.passes += 1
                        self.health.touch()
                    if mail_access is not None:
                        await mail_pass(self.health, mail_access, store, mail_objects, alerts)
                    await self.pause(0.25 if worker or plain_worker or publisher else 1)
            finally:
                self.health.ready = False
                if self.http:
                    self.http.should_exit = True
                if server_task:
                    await asyncio.wait_for(server_task, 12)

    async def run(self) -> int:
        async with AsyncExitStack() as stack:
            health = HealthServer(self.health, self.config.health_port)
            await health.start()
            stack.push_async_callback(health.close)
            loop = asyncio.get_running_loop()
            for name in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(name, self.request_stop)
            try:
                if self.config.component in {"issuer", "mcp", "google"}:
                    await self.fixtures()
                else:
                    while not self.stop.is_set():
                        try:
                            await self.session()
                        except RuntimeError:
                            return 1
                        except Exception:
                            self.health.ready = False
                            self.health.faults += 1
                            self.health.touch()
                            await self.pause(1)
                return 0
            finally:
                if self.hard_stop:
                    self.hard_stop.cancel()
                for name in (signal.SIGTERM, signal.SIGINT):
                    loop.remove_signal_handler(name)


def run_control(config: Config, environ: Mapping[str, str]) -> int:
    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(ControlService(config, environ).run())
    except Exception:
        print(json.dumps({"component": "synthetic_control", "event": "startup_failed"}), flush=True)
        return 1
