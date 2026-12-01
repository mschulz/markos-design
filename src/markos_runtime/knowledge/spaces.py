"""Bill originals in an S3-compatible bucket (DigitalOcean Spaces), with SigV4 signing on httpx2.

Same interface as BillObjects: keys are scoped by owner and domain and named by the SHA-256 of
the body. Every read checks that hash. The bucket stays private: requests are always signed,
uploads ask for a private ACL, and redirects are never followed. SigV4 needs the request time;
that is a protocol timestamp only, never stored.
"""

import hashlib
import hmac
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID
from xml.etree import ElementTree

import httpx2  # type: ignore[import-not-found,unused-ignore]

from markos_runtime.knowledge.objects import LIMITS, BillObjectError

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
REGION = re.compile(r"[a-z0-9-]{1,32}")
PREFIX = re.compile(r"[a-z0-9-]{1,32}")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def signature_key(secret: str, day: str, region: str) -> bytes:
    key = ("AWS4" + secret).encode()
    for part in (day, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return key


def authorization(
    method: str,
    path: str,
    headers: dict[str, str],
    *,
    access_key: str,
    secret_key: str,
    region: str,
    query: str = "",
) -> str:
    """Return the SigV4 Authorization header.

    Headers must hold host, x-amz-date and x-amz-content-sha256.
    """
    names = sorted(name.lower() for name in headers)
    values = {name.lower(): " ".join(value.strip().split()) for name, value in headers.items()}
    signed = ";".join(names)
    canonical = "\n".join(
        [
            method,
            quote(path, safe="/-_.~"),
            query,
            "".join(f"{name}:{values[name]}\n" for name in names),
            signed,
            values["x-amz-content-sha256"],
        ]
    )
    stamp = values["x-amz-date"]
    scope = f"{stamp[:8]}/{region}/s3/aws4_request"
    to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()]
    )
    key = signature_key(secret_key, stamp[:8], region)
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    credential = f"Credential={access_key}/{scope}"
    return f"AWS4-HMAC-SHA256 {credential}, SignedHeaders={signed}, Signature={signature}"


@dataclass
class SpacesObjects:
    endpoint: str
    region: str
    bucket: str
    access_key: str
    secret_key: str = field(repr=False)
    prefix: str = "bills"
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC), repr=False)
    transport: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        parts = urlsplit(self.endpoint)
        secure = parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK)
        if (
            not secure
            or not parts.hostname
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
            or parts.username
            or parts.password
        ):
            raise BillObjectError("HTTPS object store endpoint required")
        if not (
            BUCKET.fullmatch(self.bucket)
            and REGION.fullmatch(self.region)
            and PREFIX.fullmatch(self.prefix)
            and self.access_key
            and self.secret_key
        ):
            raise BillObjectError("valid object store settings required")
        self.base = f"{parts.scheme}://{parts.netloc}"
        self.host = parts.netloc
        self.http = httpx2.Client(
            timeout=httpx2.Timeout(30.0, connect=5.0),
            limits=httpx2.Limits(max_connections=4),
            follow_redirects=False,
            trust_env=False,
            transport=self.transport,
        )

    def key(self, owner: UUID, domain: str, digest: str, suffix: str) -> str:
        if not owner.int or domain not in {"personal", "research", "work"}:
            raise BillObjectError("valid bill scope required")
        if not re.fullmatch(r"[a-f0-9]{64}", digest) or suffix not in LIMITS:
            raise BillObjectError("invalid bill source reference")
        return f"/{self.bucket}/{self.prefix}/{owner}/{domain}/{digest}{suffix}"

    def request(self, method: str, path: str, body: bytes = b"", query: str = "") -> Any:
        headers = {
            "host": self.host,
            "x-amz-date": self.clock().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"),
            "x-amz-content-sha256": hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256,
        }
        if method == "PUT":
            headers["x-amz-acl"] = "private"
            headers["content-type"] = "application/octet-stream"
        headers["authorization"] = authorization(
            method,
            path,
            headers,
            access_key=self.access_key,
            secret_key=self.secret_key,
            region=self.region,
            query=query,
        )
        url = self.base + quote(path, safe="/-_.~") + ("?" + query if query else "")
        built = self.http.build_request(method, url, headers=headers, content=body or None)
        try:
            return self.http.send(built, stream=True)
        except httpx2.HTTPError as error:
            raise BillObjectError("bill object store unavailable", "network") from error

    def fetch(self, path: str, limit: int) -> bytes | None:
        """Return the object body, or None when it does not exist."""
        response = self.request("GET", path)
        try:
            status = response.status_code
            if status == 404:
                return None
            if status != 200:
                raise BillObjectError("bill object store refused the read", "read", status)
            body = b""
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > limit:
                    break
        except httpx2.HTTPError as error:
            raise BillObjectError("bill object store unavailable", "network") from error
        finally:
            response.close()
        if not 0 < len(body) <= limit:
            raise BillObjectError("invalid bill original", "integrity")
        return body

    def put(self, owner: UUID, domain: str, body: bytes, suffix: str = ".txt") -> str:
        if suffix not in LIMITS or not body or len(body) > LIMITS[suffix]:
            raise BillObjectError("bounded bill original required")
        digest = hashlib.sha256(body).hexdigest()
        path = self.key(owner, domain, digest, suffix)
        existing = self.fetch(path, LIMITS[suffix])
        if existing is not None:
            if existing != body:
                raise BillObjectError("bill original integrity check failed", "integrity")
            return digest
        # The signed payload hash makes the store reject a body changed in transit.
        response = self.request("PUT", path, body)
        response.close()
        if response.status_code != 200:
            raise BillObjectError(
                "bill object store refused the write", "write", response.status_code
            )
        return digest

    def delete(self, owner: UUID, domain: str, digest: str, suffix: str) -> None:
        response = self.request("DELETE", self.key(owner, domain, digest, suffix))
        response.close()
        if response.status_code not in {200, 204, 404}:
            raise BillObjectError(
                "bill object store refused the delete", "delete", response.status_code
            )

    def log_tombstone(self, owner: UUID, domain: str, name: str, body: bytes) -> None:
        """Write one deletion record outside the database, so a restore can reapply it."""
        path = f"/{self.bucket}/{self.prefix}-tombstones/{owner}/{domain}/{name}.json"
        response = self.request("PUT", path, body)
        response.close()
        if response.status_code != 200:
            raise BillObjectError(
                "tombstone log refused the write", "tombstone", response.status_code
            )

    def tombstones(self) -> list[bytes]:
        """Every logged deletion record. Fails rather than return a partial list."""
        return [self.fetch(f"/{self.bucket}/{key}", 4096) or b"" for key in self.tombstone_keys()]

    def tombstone_keys(self) -> list[str]:
        """The object key of every logged deletion record."""
        prefix = quote(self.prefix + "-tombstones/", safe="-_.~")
        keys: list[str] = []
        token = ""
        while True:
            # SigV4 signs the query as given, so the parameters stay in sorted order.
            query = f"list-type=2&prefix={prefix}"
            if token:
                query = f"continuation-token={quote(token, safe='-_.~')}&" + query
            response = self.request("GET", f"/{self.bucket}", query=query)
            listing = response.read()
            response.close()
            if response.status_code != 200:
                raise BillObjectError("tombstone log refused the listing")
            root = ElementTree.fromstring(listing)
            ns = {"s3": root.tag.split("}")[0].strip("{")}
            keys += [k.text or "" for k in root.findall("s3:Contents/s3:Key", ns)]
            if root.findtext("s3:IsTruncated", namespaces=ns) != "true":
                break
            token = root.findtext("s3:NextContinuationToken", namespaces=ns) or ""
            if not token:
                raise BillObjectError("tombstone log listing has no continuation token")
        return keys

    def read(self, owner: UUID, domain: str, digest: str, suffix: str = ".txt") -> bytes:
        path = self.key(owner, domain, digest, suffix)
        body = self.fetch(path, LIMITS[suffix])
        if body is None:
            raise BillObjectError("bill original missing", "missing")
        if hashlib.sha256(body).hexdigest() != digest:
            raise BillObjectError("bill original integrity check failed", "integrity")
        return body


@dataclass
class MirroredObjects:
    """Bill originals in a primary bucket. Saves and erasures also go to a backup bucket.

    Reads use the primary only. A failed backup write or erase fails the whole call, so
    a stored bill always has a backup and an erased bill never keeps one.
    """

    primary: SpacesObjects
    backup: SpacesObjects

    def put(self, owner: UUID, domain: str, body: bytes, suffix: str = ".txt") -> str:
        digest = self.primary.put(owner, domain, body, suffix)
        self.backup.put(owner, domain, body, suffix)
        return digest

    def read(self, owner: UUID, domain: str, digest: str, suffix: str = ".txt") -> bytes:
        return self.primary.read(owner, domain, digest, suffix)

    def delete(self, owner: UUID, domain: str, digest: str, suffix: str) -> None:
        self.primary.delete(owner, domain, digest, suffix)
        self.backup.delete(owner, domain, digest, suffix)

    def log_tombstone(self, owner: UUID, domain: str, name: str, body: bytes) -> None:
        self.primary.log_tombstone(owner, domain, name, body)
        self.backup.log_tombstone(owner, domain, name, body)


Original = tuple[UUID, str, str, str]


def copy_originals(
    primary: SpacesObjects, backup: SpacesObjects, originals: list[Original], write: bool
) -> dict[str, int]:
    """Make both buckets hold every listed original and every deletion record.

    `originals` comes from the database, so an erased bill is never copied back. Each
    copy passes its fingerprint check first. With `write` false, only count.
    """
    counts = {"present": 0, "copied": 0, "lost": 0, "tombstones": 0}
    for owner, domain, digest, suffix in originals:
        bodies: list[bytes | None] = []
        for store in (primary, backup):
            try:
                bodies.append(store.read(owner, domain, digest, suffix))
            except BillObjectError as error:
                if error.step != "missing":
                    raise
                bodies.append(None)
        if None not in bodies:
            counts["present"] += 1
            continue
        body = bodies[0] or bodies[1]
        if body is None:
            counts["lost"] += 1
            continue
        if write:
            (backup if bodies[0] else primary).put(owner, domain, body, suffix)
        counts["copied"] += 1

    def records(store: SpacesObjects) -> set[str]:
        # Keys without the "<prefix>-tombstones/" part: "<owner>/<domain>/<name>.json".
        return {key.split("/", 1)[1] for key in store.tombstone_keys()}

    for source, target in ((primary, backup), (backup, primary)):
        for key in sorted(records(source) - records(target)):
            if write:
                path = f"/{source.bucket}/{source.prefix}-tombstones/{key}"
                record = source.fetch(path, 4096)
                folder, scope, name = key.removesuffix(".json").split("/")
                if record is not None:
                    target.log_tombstone(UUID(folder), scope, name, record)
            counts["tombstones"] += 1
    return counts
