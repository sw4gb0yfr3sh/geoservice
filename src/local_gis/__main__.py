import logging

import psycopg
import uvicorn
from pydantic import ValidationError

from local_gis.api import create_app
from local_gis.config import Settings
from local_gis.operator_config import load_operator
from local_gis.storage_report import check_live
from local_gis.db import SchemaError
from local_gis.db.migrate import migrate


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    try:
        settings = Settings()
    except ValidationError as exc:
        fields = ", ".join(str(error["loc"][0]) for error in exc.errors())
        raise SystemExit(f"Check environment settings for {fields}") from None
    try:
        load_operator()
        check_live(settings.data_root)
    except (RuntimeError, OSError) as exc:
        raise SystemExit(str(exc)) from None
    try:
        migrate(settings.active())
    except (psycopg.Error, SchemaError, OSError) as exc:
        logging.error("Startup check failed (%s). Check DB, configuration and DATA_ROOT, then rerun migrations.", type(exc).__name__)
    else:
        logging.info("Platform schema verified")
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        access_log=False,
        server_header=False,
    )


if __name__ == "__main__":
    main()
