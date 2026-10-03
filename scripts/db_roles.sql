-- И-8: three Postgres roles in place of the image's superuser.
--
-- Until this file runs, the API, the bot, alembic and pg_dump all connect as the
-- role the postgres image created from POSTGRES_USER, which is a superuser and
-- owns every table. A single SQL injection on that connection is a shell on the
-- database container (`COPY ... TO PROGRAM`). After it:
--
--   prometheya_migrate  owns the schema; alembic connects as it at container
--                       start (MIGRATION_DATABASE_URL). Not a superuser.
--   prometheya_app      the API and the bot (DATABASE_URL): SELECT, INSERT,
--                       UPDATE, DELETE and the sequences -- no CREATE, ALTER,
--                       DROP, TRUNCATE, no COPY TO PROGRAM.
--   prometheya_backup   the nightly pg_dump (BACKUP_DATABASE_URL): reads every
--                       table through pg_read_all_data and writes nothing here.
--                       CREATEDB because the job proves each dump by restoring
--                       it into a throwaway database of its own.
--
-- The superuser itself stays: the db container's entrypoint and a person at
-- `psql` in an emergency still need it. Nothing in the backend connects as it
-- once the three URLs are set.
--
-- Run as the superuser, in the database the plant uses, in a quiet window:
--
--   docker exec -i prometheya_postgres psql -U <POSTGRES_USER> -d <POSTGRES_DB> \
--       -v ON_ERROR_STOP=1 < scripts/db_roles.sql
--
-- Idempotent: a second run changes nothing and prints the same counts. It sets
-- no password -- a role without one cannot log in yet; the passwords are typed
-- at the psql prompt afterwards (`\password prometheya_app` and the other two),
-- never on a command line. The order of the window is in docs/database.md,
-- «Database roles (И-8)».
--
-- Pure SQL on purpose (no psql meta-commands): scripts/check_db_roles.py runs
-- this same text through psycopg in CI.

BEGIN;

-- Every ALTER ... OWNER below takes an ACCESS EXCLUSIVE lock. Waiting behind a
-- long request is fine for a few seconds; hanging the plant is not.
SET LOCAL lock_timeout = '10s';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prometheya_migrate') THEN
        CREATE ROLE prometheya_migrate LOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prometheya_app') THEN
        CREATE ROLE prometheya_app LOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prometheya_backup') THEN
        CREATE ROLE prometheya_backup LOGIN;
    END IF;
END $$;

-- Restated on every run, so a role somebody widened by hand is put back.
ALTER ROLE prometheya_migrate LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE prometheya_app     LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE prometheya_backup  LOGIN NOSUPERUSER CREATEDB   NOCREATEROLE NOREPLICATION NOBYPASSRLS;

GRANT pg_read_all_data TO prometheya_backup;

DO $$
BEGIN
    EXECUTE format(
        'GRANT CONNECT, TEMPORARY ON DATABASE %I '
        'TO prometheya_migrate, prometheya_app, prometheya_backup',
        current_database()
    );
END $$;

-- Postgres 15 already creates `public` without CREATE for PUBLIC; a volume that
-- was initialised by an older image would still have it, and then the app could
-- create tables after all.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO prometheya_migrate;
GRANT USAGE ON SCHEMA public TO prometheya_app, prometheya_backup;

-- The schema changes hands. REASSIGN OWNED cannot be used: the image's superuser
-- is the bootstrap role, and Postgres refuses to reassign what it owns because
-- the system catalogs are among it. So every object in `public` is walked,
-- leaving alone whatever belongs to an extension (none today).
DO $$
DECLARE
    r record;
    moved_tables integer := 0;
    moved_sequences integer := 0;
    moved_types integer := 0;
    moved_routines integer := 0;
BEGIN
    FOR r IN
        SELECT c.oid::regclass AS name, c.relkind
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND c.relowner <> 'prometheya_migrate'::regrole
          AND NOT EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e'
          )
    LOOP
        EXECUTE format(
            'ALTER %s %s OWNER TO prometheya_migrate',
            CASE r.relkind
                WHEN 'v' THEN 'VIEW'
                WHEN 'm' THEN 'MATERIALIZED VIEW'
                WHEN 'f' THEN 'FOREIGN TABLE'
                ELSE 'TABLE'
            END,
            r.name
        );
        moved_tables := moved_tables + 1;
    END LOOP;

    -- A serial or identity sequence moves with its table above, and Postgres
    -- refuses to move it on its own; only a free-standing sequence is left
    -- ('e' is an extension's, as above).
    FOR r IN
        SELECT c.oid::regclass AS name
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind = 'S'
          AND c.relowner <> 'prometheya_migrate'::regrole
          AND NOT EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid = 'pg_class'::regclass
                AND d.objid = c.oid
                AND d.deptype IN ('a', 'i', 'e')
          )
    LOOP
        EXECUTE format('ALTER SEQUENCE %s OWNER TO prometheya_migrate', r.name);
        moved_sequences := moved_sequences + 1;
    END LOOP;

    -- Enums and domains; a table's own row type moves with the table.
    FOR r IN
        SELECT t.oid::regtype AS name, t.typtype
        FROM pg_type t
        JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE n.nspname = 'public'
          AND t.typtype IN ('e', 'd')
          AND t.typowner <> 'prometheya_migrate'::regrole
          AND NOT EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e'
          )
    LOOP
        EXECUTE format(
            'ALTER %s %s OWNER TO prometheya_migrate',
            CASE r.typtype WHEN 'd' THEN 'DOMAIN' ELSE 'TYPE' END,
            r.name
        );
        moved_types := moved_types + 1;
    END LOOP;

    FOR r IN
        SELECT p.oid::regprocedure AS name, p.prokind
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public'
          AND p.proowner <> 'prometheya_migrate'::regrole
          AND NOT EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e'
          )
    LOOP
        EXECUTE format(
            'ALTER %s %s OWNER TO prometheya_migrate',
            CASE r.prokind
                WHEN 'p' THEN 'PROCEDURE'
                WHEN 'a' THEN 'AGGREGATE'
                ELSE 'FUNCTION'
            END,
            r.name
        );
        moved_routines := moved_routines + 1;
    END LOOP;

    RAISE NOTICE '[РОЛІ] Передано prometheya_migrate: таблиць і представлень %, послідовностей %, типів %, функцій %',
        moved_tables, moved_sequences, moved_types, moved_routines;
END $$;

-- What the app may do with what exists today...
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO prometheya_app;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO prometheya_app;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO prometheya_app;

-- ...and with whatever a later migration creates. Without these lines the first
-- deploy that adds a table would answer every request on it with 42501.
ALTER DEFAULT PRIVILEGES FOR ROLE prometheya_migrate IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO prometheya_app;
ALTER DEFAULT PRIVILEGES FOR ROLE prometheya_migrate IN SCHEMA public
    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO prometheya_app;
ALTER DEFAULT PRIVILEGES FOR ROLE prometheya_migrate IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO prometheya_app;

-- Rules the superuser set up for its own future objects stop at the last table
-- it created: from now on prometheya_migrate creates them. On the plant one such
-- rule exists -- a read-only reporting role gets SELECT on every new table that
-- way (read 03.10.2026) -- and it would silently stop seeing each table a later
-- migration adds. So every rule of the superuser's, in `public` or global, is
-- copied onto prometheya_migrate as it stands; nothing is named here, the
-- superuser's own rules are left in place, and a second run copies the same
-- rules again, which Postgres treats as nothing new.
DO $$
DECLARE
    rule record;
    copied integer := 0;
BEGIN
    FOR rule IN
        SELECT d.defaclnamespace = 0 AS everywhere,
               d.defaclobjtype AS objtype,
               a.privilege_type,
               a.is_grantable,
               CASE WHEN a.grantee = 0 THEN 'PUBLIC'
                    ELSE quote_ident(pg_get_userbyid(a.grantee)) END AS grantee
        FROM pg_default_acl d
        LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace
        CROSS JOIN LATERAL aclexplode(d.defaclacl) a
        WHERE d.defaclrole = (SELECT oid FROM pg_roles WHERE rolname = current_user)
          AND (d.defaclnamespace = 0 OR n.nspname = 'public')
          AND d.defaclobjtype IN ('r', 'S', 'f', 'T')
          AND a.grantee <> d.defaclrole
    LOOP
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE prometheya_migrate %s GRANT %s ON %s TO %s%s',
            CASE WHEN rule.everywhere THEN '' ELSE 'IN SCHEMA public' END,
            rule.privilege_type,
            CASE rule.objtype
                WHEN 'r' THEN 'TABLES'
                WHEN 'S' THEN 'SEQUENCES'
                WHEN 'f' THEN 'FUNCTIONS'
                ELSE 'TYPES'
            END,
            rule.grantee,
            CASE WHEN rule.is_grantable THEN ' WITH GRANT OPTION' ELSE '' END
        );
        copied := copied + 1;
    END LOOP;
    RAISE NOTICE '[РОЛІ] Правил «права за замовчуванням» суперкористувача перенесено на prometheya_migrate: %', copied;
END $$;

-- The revision marker is alembic's: the app may read it, never move it.
DO $$
BEGIN
    IF to_regclass('public.alembic_version') IS NOT NULL THEN
        REVOKE INSERT, UPDATE, DELETE ON public.alembic_version FROM prometheya_app;
    END IF;
END $$;

DO $$
DECLARE
    tables integer;
    granted integer;
BEGIN
    SELECT count(*) INTO tables
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p');

    SELECT count(*) INTO granted
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
      AND has_table_privilege('prometheya_app', c.oid, 'SELECT');

    RAISE NOTICE '[РОЛІ] Таблиць у public: %, з них prometheya_app читає: %', tables, granted;
    IF granted <> tables THEN
        RAISE EXCEPTION 'prometheya_app не читає % таблиць із %', tables - granted, tables;
    END IF;
END $$;

COMMIT;
