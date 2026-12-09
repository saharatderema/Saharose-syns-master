CREATE DATABASE IF NOT EXISTS district_db
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;
USE district_db;

CREATE TABLE IF NOT EXISTS sql_mapping (
    id INT NOT NULL AUTO_INCREMENT,
    task_code VARCHAR(50) NOT NULL,
    task_name VARCHAR(150) NOT NULL,
    jhcis_extract_sql LONGTEXT NULL,
    jhcis_excluded_sql LONGTEXT NULL,
    jhcis_excluded_source_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    district_table VARCHAR(128) NOT NULL,
    host_staging_table VARCHAR(128) NOT NULL,
    host_procedure_name VARCHAR(128) NOT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    sort_order INT NOT NULL DEFAULT 0,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_sql_mapping_task_code (task_code),
    KEY ix_sql_mapping_active_order (is_active, sort_order)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sql_mapping_primary_keys (
    mapping_id INT NOT NULL,
    sql_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    columns_json LONGTEXT NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (mapping_id),
    CONSTRAINT fk_mapping_primary_keys_mapping
        FOREIGN KEY (mapping_id) REFERENCES sql_mapping (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

SET @ddl = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE()
       AND TABLE_NAME = 'sql_mapping'
       AND COLUMN_NAME = 'f43_filename') = 0,
    'ALTER TABLE sql_mapping ADD COLUMN f43_filename VARCHAR(100) NULL AFTER host_procedure_name',
    'SELECT 1'
);
PREPARE district_stmt FROM @ddl;
EXECUTE district_stmt;
DEALLOCATE PREPARE district_stmt;

CREATE TABLE IF NOT EXISTS org_person (
    pcucodeperson VARCHAR(100) NOT NULL,
    pid INT NOT NULL,
    hcode INT NULL,
    idcard VARCHAR(100) NULL,
    titlecode VARCHAR(100) NULL,
    fname VARCHAR(100) NULL,
    lname VARCHAR(100) NULL,
    birth DATE NULL,
    age_y BIGINT NULL,
    age_m BIGINT NULL,
    age_d BIGINT NULL,
    sex VARCHAR(100) NULL,
    nation VARCHAR(100) NULL,
    religion VARCHAR(100) NULL,
    marystatus VARCHAR(100) NULL,
    occupa VARCHAR(100) NULL,
    bloodgroup VARCHAR(100) NULL,
    typelive VARCHAR(100) NULL,
    mobile VARCHAR(100) NULL,
    hno VARCHAR(100) NULL,
    villcode VARCHAR(100) NULL,
    moo VARCHAR(100) NULL,
    tambon VARCHAR(100) NULL,
    ampher VARCHAR(100) NULL,
    changwat VARCHAR(100) NULL,
    xgis VARCHAR(100) NULL,
    ygis VARCHAR(100) NULL,
    d_update DATETIME NULL,
    PRIMARY KEY (pcucodeperson, pid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

SET @ddl = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE()
       AND TABLE_NAME = 'org_person'
       AND INDEX_NAME = 'idx_hosp_hid') = 0,
    'CREATE INDEX idx_hosp_hid ON org_person (pcucodeperson, hcode)',
    'SELECT 1'
);
PREPARE district_stmt FROM @ddl;
EXECUTE district_stmt;
DEALLOCATE PREPARE district_stmt;

INSERT INTO sql_mapping (
    task_code,
    task_name,
    jhcis_extract_sql,
    district_table,
    host_staging_table,
    host_procedure_name,
    f43_filename,
    is_active,
    sort_order
) SELECT
    'PERSON',
    'ข้อมูลบุคคล',
    'SELECT p.pcucodeperson, p.pid, p.hcode, p.idcard, c.titlecode, p.fname, p.lname, p.birth, p.sex, p.nation, p.religion, p.marystatus, p.occupa, p.bloodgroup, p.typelive, p.mobile, h.hno, h.villcode, h.xgis, h.ygis, p.dateupdate AS d_update FROM person p LEFT JOIN house h ON p.pcucodeperson = h.pcucode AND p.hcode = h.hcode INNER JOIN ctitle c ON p.prename = c.titlecode',
    'org_person',
    'store_person',
    'sp_merge_person',
    'PERSON.txt',
    1,
    10
WHERE NOT EXISTS (
    SELECT 1 FROM sql_mapping WHERE task_code = 'PERSON'
);
