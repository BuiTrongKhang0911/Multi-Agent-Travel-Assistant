from alembic import context
from app.database import create_pool


def migrate(connection):
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    migrate(connection)
else:
    engine = create_pool()
    try:
        with engine.connect() as db:
            migrate(db)
    finally:
        engine.dispose()
