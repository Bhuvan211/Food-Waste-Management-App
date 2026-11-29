# Purpose: Drop and recreate the Food Waste Management database after explicit confirmation.
# Depends on: SQLModel metadata and database.py startup/seed helpers.
# Called by: an administrator running the documented reset command by hand.

import logging

from sqlmodel import SQLModel

from database import create_tables_and_seed, engine
from models import CompostRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("food-waste-reset")


def reset_database() -> None:
    # Delete and recreate application tables only after the exact RESET confirmation.
    # Inputs: interactive console confirmation. Return: None. Errors: database errors propagate.
    confirmation = input("This permanently deletes all application data. Type RESET to continue: ")
    if confirmation != "RESET":
        logger.info("Database reset cancelled.")
        return
    SQLModel.metadata.drop_all(engine)
    create_tables_and_seed()
    logger.info("Database tables were recreated.")


if __name__ == "__main__":
    # Run the destructive operation only when this file is executed directly.
    reset_database()
