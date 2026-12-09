-- Run only after a verified backup and during a coordinated sync outage.
-- This one-time migration targets the existing legacy org_person schema.
-- MySQL DDL commits implicitly; do not run it automatically or retry blindly.
ALTER TABLE org_person
    MODIFY COLUMN pid VARCHAR(100) NOT NULL,
    MODIFY COLUMN hcode VARCHAR(100) NULL,
    ADD COLUMN hn VARCHAR(255) NULL,
    ADD COLUMN occupation_old VARCHAR(255) NULL,
    ADD COLUMN race VARCHAR(255) NULL,
    ADD COLUMN education VARCHAR(255) NULL,
    ADD COLUMN fstatus VARCHAR(255) NULL,
    ADD COLUMN father VARCHAR(255) NULL,
    ADD COLUMN mother VARCHAR(255) NULL,
    ADD COLUMN couple VARCHAR(255) NULL,
    ADD COLUMN vstatus VARCHAR(255) NULL,
    ADD COLUMN movein VARCHAR(255) NULL,
    ADD COLUMN discharge VARCHAR(255) NULL,
    ADD COLUMN ddischarge VARCHAR(255) NULL,
    ADD COLUMN rhgroup VARCHAR(255) NULL,
    ADD COLUMN labor VARCHAR(255) NULL,
    ADD COLUMN passport VARCHAR(255) NULL,
    ADD COLUMN telephone VARCHAR(255) NULL;
