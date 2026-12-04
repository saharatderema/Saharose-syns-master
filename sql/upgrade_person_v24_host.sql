-- Run only after a verified backup and during a coordinated sync outage.
-- This one-time migration targets the existing legacy store_person/real_person.
-- MySQL DDL commits implicitly; do not run it automatically or retry blindly.
-- sp_merge_person is left unchanged. Register sp_merge_person_v24 only after
-- both databases and the new procedure have been verified.
-- The new procedure preserves the inspected host's VALUES(xgis/ygis) and
-- DELETE staging behavior; compare the deployed procedure before applying.
ALTER TABLE store_person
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

ALTER TABLE real_person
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

DELIMITER $$
CREATE PROCEDURE sp_merge_person_v24()
BEGIN
    INSERT INTO real_person (
        pcucodeperson, pid, hcode, idcard, titlecode, fname, lname, birth,
        age_y, age_m, age_d, sex, nation, religion, marystatus, occupa,
        bloodgroup, typelive, mobile, hno, villcode, moo, tambon, ampher,
        changwat, xgis, ygis, d_update, hn, occupation_old, race, education,
        fstatus, father, mother, couple, vstatus, movein, discharge, ddischarge,
        rhgroup, labor, passport, telephone, last_synced_at
    )
    SELECT
        pcucodeperson, pid, hcode, idcard, titlecode, fname, lname, birth,
        age_y, age_m, age_d, sex, nation, religion, marystatus, occupa,
        bloodgroup, typelive, mobile, hno, villcode, moo, tambon, ampher,
        changwat, xgis, ygis, d_update, hn, occupation_old, race, education,
        fstatus, father, mother, couple, vstatus, movein, discharge, ddischarge,
        rhgroup, labor, passport, telephone, CURRENT_TIMESTAMP
    FROM store_person
    ON DUPLICATE KEY UPDATE
        hcode = VALUES(hcode),
        idcard = VALUES(idcard),
        titlecode = VALUES(titlecode),
        fname = VALUES(fname),
        lname = VALUES(lname),
        birth = VALUES(birth),
        age_y = VALUES(age_y),
        age_m = VALUES(age_m),
        age_d = VALUES(age_d),
        sex = VALUES(sex),
        nation = VALUES(nation),
        religion = VALUES(religion),
        marystatus = VALUES(marystatus),
        occupa = VALUES(occupa),
        bloodgroup = VALUES(bloodgroup),
        typelive = VALUES(typelive),
        mobile = VALUES(mobile),
        hno = VALUES(hno),
        villcode = VALUES(villcode),
        moo = VALUES(moo),
        tambon = VALUES(tambon),
        ampher = VALUES(ampher),
        changwat = VALUES(changwat),
        xgis = VALUES(xgis),
        ygis = VALUES(ygis),
        d_update = VALUES(d_update),
        hn = VALUES(hn),
        occupation_old = VALUES(occupation_old),
        race = VALUES(race),
        education = VALUES(education),
        fstatus = VALUES(fstatus),
        father = VALUES(father),
        mother = VALUES(mother),
        couple = VALUES(couple),
        vstatus = VALUES(vstatus),
        movein = VALUES(movein),
        discharge = VALUES(discharge),
        ddischarge = VALUES(ddischarge),
        rhgroup = VALUES(rhgroup),
        labor = VALUES(labor),
        passport = VALUES(passport),
        telephone = VALUES(telephone),
        last_synced_at = CURRENT_TIMESTAMP;
    DELETE FROM store_person;
END$$
DELIMITER ;
