-- Purpose: Create the application role and database during the official PostgreSQL first start.
-- Depends on: APP_DB_USER, APP_DB_PASSWORD, and APP_DB_NAME from the database container environment.
-- Called by: the PostgreSQL image's initialization runner through docker-compose.yml.

\getenv app_db_user APP_DB_USER
\getenv app_db_password APP_DB_PASSWORD
\getenv app_db_name APP_DB_NAME

CREATE ROLE :"app_db_user" LOGIN PASSWORD :'app_db_password';
CREATE DATABASE :"app_db_name" OWNER :"app_db_user";
