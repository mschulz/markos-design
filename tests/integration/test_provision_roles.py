"""The database step's role setup reruns as a non-superuser admin, as on Supabase."""

import asyncio
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from markos_runtime.contracts.base import ContractError
from markos_runtime.provision import roles


def test_roles_rerun_as_a_non_superuser_admin(admin_dsn: str) -> None:
    tag = uuid4().hex[:12]
    admin, group, login, bad = (f"m7n_{kind}_{tag}" for kind in ("adm", "grp", "log", "bad"))

    async def scenario() -> None:
        async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
            # Supabase's postgres: CREATEROLE, CREATEDB and BYPASSRLS, but not SUPERUSER.
            await conn.execute(
                sql.SQL("CREATE ROLE {} NOLOGIN CREATEROLE CREATEDB BYPASSRLS").format(
                    sql.Identifier(admin)
                )
            )
            await conn.execute(
                sql.SQL("CREATE ROLE {} NOLOGIN CREATEDB").format(sql.Identifier(bad))
            )
            try:
                await conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(admin)))
                await roles(conn, (group,), {login: "first-password"})
                # The rerun used to fail here with "permission denied to alter role".
                await roles(conn, (group,), {login: "second-password"})
                found = await (
                    await conn.execute(
                        "SELECT rolname, rolcanlogin, rolsuper OR rolcreatedb OR rolcreaterole "
                        "OR rolbypassrls FROM pg_roles WHERE rolname IN (%s, %s) ORDER BY 1",
                        (group, login),
                    )
                ).fetchall()
                assert found == [(group, False, False), (login, True, False)]
                with pytest.raises(ContractError, match="admin rights"):
                    await roles(conn, (bad,), {})
            finally:
                await conn.execute("RESET ROLE")
                for role in (group, login, bad, admin):
                    await conn.execute(
                        sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                    )

    asyncio.run(scenario())
