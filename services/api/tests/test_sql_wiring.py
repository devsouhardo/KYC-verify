"""G0.8 flip wiring — hermetic: SQLStore construction never touches a
database (reflection is lazy), and the connector path builds an IAM-auth
pg8000 engine from the Terraform-set env pieces."""

from unittest import mock

from app.db import SQLStore


def test_dsn_construction_is_connection_free():
    s = SQLStore("postgresql://nobody:x@127.0.0.1:1/void")  # nothing listens on :1
    assert s._engine.url.drivername == "postgresql+psycopg"  # and no connect happened


def test_connector_path_builds_iam_pg8000_engine():
    connector = mock.MagicMock()
    with mock.patch("google.cloud.sql.connector.Connector", return_value=connector) as ctor:
        s = SQLStore(instance="proj:region:veritas-pg", db="veritas", user="sa-veritas-api@proj.iam")
    ctor.assert_called_once()
    assert s._engine.url.drivername == "postgresql+pg8000"
    connector.connect.assert_not_called()  # creator runs per-connection, not at boot
    s._engine.pool._creator()  # what a real checkout would invoke
    connector.connect.assert_called_once_with(
        "proj:region:veritas-pg", "pg8000",
        user="sa-veritas-api@proj.iam", db="veritas", enable_iam_auth=True,
    )
