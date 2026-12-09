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
