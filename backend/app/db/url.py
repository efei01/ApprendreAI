def to_sqlalchemy_url(database_url: str) -> str:
    """Make a plain PostgreSQL URL use the psycopg 3 driver.

    Hosting platforms (e.g. Railway) hand out URLs like `postgresql://...` or
    `postgres://...`. On its own, SQLAlchemy reads those as "use psycopg2", which
    is not installed; the `+psycopg` suffix selects the driver we actually use.
    """
    for prefix in ("postgresql://", "postgres://"):
        if database_url.startswith(prefix):
            return "postgresql+psycopg://" + database_url.removeprefix(prefix)
    return database_url
