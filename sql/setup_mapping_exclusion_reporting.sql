ALTER TABLE sql_mapping
    ADD COLUMN jhcis_excluded_sql LONGTEXT NULL AFTER jhcis_extract_sql,
    ADD COLUMN jhcis_excluded_source_sha256 CHAR(64)
        CHARACTER SET ascii COLLATE ascii_bin NULL AFTER jhcis_excluded_sql;
