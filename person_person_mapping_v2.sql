SELECT DISTINCT
    person.pcucodeperson AS pcucodeperson,
    NULLIF(TRIM(person.idcard), '') AS idcard,
    person.pid AS pid,
    person.hcode AS hcode,
    (CASE
        WHEN person.prename IN ('001','1','นาย') THEN '001'
        WHEN person.prename IN ('002','2','นางสาว','น.ส.') THEN '002'
        WHEN person.prename IN ('003','3','นาง') THEN '003'
        WHEN person.prename IN ('004','4','เด็กชาย','ด.ช.') THEN '004'
        WHEN person.prename IN ('005','5','เด็กหญิง','ด.ญ.') THEN '005'
        WHEN TRIM(IFNULL(person.prename, '')) != '' THEN LPAD(TRIM(person.prename), 3, '0')
        ELSE '999'
    END) AS titlecode,
    TRIM(person.fname) AS fname,
    TRIM(person.lname) AS lname,
    person.pid AS hn,
    IF(person.sex IN ('1','2'), person.sex, '1') AS sex,
    IF(person.birth IS NULL OR CAST(person.birth AS CHAR) = '0000-00-00' OR person.birth = '0000-00-00', CAST(NULL AS DATE), person.birth) AS birth,
    TIMESTAMPDIFF(YEAR, person.birth, CURDATE()) AS age_y,
    TIMESTAMPDIFF(MONTH, person.birth, CURDATE()) % 12 AS age_m,
    DATEDIFF(CURDATE(), DATE_ADD(person.birth, INTERVAL TIMESTAMPDIFF(MONTH, person.birth, CURDATE()) MONTH)) AS age_d,
    (CASE person.marystatus
        WHEN '1' THEN '1'
        WHEN '2' THEN '2'
        WHEN '3' THEN '3'
        WHEN '4' THEN '4'
        WHEN '5' THEN '5'
        WHEN '6' THEN '6'
        ELSE '9'
    END) AS marystatus,
    IF(TRIM(IFNULL(person.occupa, '')) != '', LPAD(TRIM(person.occupa), 3, '0'), '000') AS occupa,
    IF(TRIM(IFNULL(person.origin, '')) != '', LPAD(TRIM(person.origin), 3, '0'), '099') AS race,
    IF(TRIM(IFNULL(person.nation, '')) != '', LPAD(TRIM(person.nation), 3, '0'), '099') AS nation,
    IF(TRIM(IFNULL(person.religion, '')) != '', LPAD(TRIM(person.religion), 2, '0'), '99') AS religion,
    IF(TRIM(IFNULL(person.educate, '')) != '', LPAD(TRIM(person.educate), 2, '0'), '99') AS education,
    IF(person.familyposition IN ('1','2'), person.familyposition, '2') AS fstatus,
    NULLIF(TRIM(person.fatherid), '') AS father,
    NULLIF(TRIM(person.motherid), '') AS mother,
    NULLIF(TRIM(person.mateid), '') AS couple,
    (CASE
        WHEN person.typelive IN ('1','2','3','4','5') THEN person.typelive
        ELSE '9'
    END) AS vstatus,
    IF(person.datein IS NULL OR CAST(person.datein AS CHAR) = '0000-00-00', CAST(NULL AS DATE), DATE_FORMAT(person.datein, '%Y%m%d')) AS movein,
    (CASE person.dischargetype
        WHEN '1' THEN '1'
        WHEN '2' THEN '2'
        WHEN '3' THEN '3'
        WHEN '9' THEN '9'
        ELSE '9'
    END) AS discharge,
    (CASE UPPER(TRIM(IFNULL(person.bloodgroup, '')))
        WHEN 'A' THEN '1'
        WHEN 'B' THEN '2'
        WHEN 'AB' THEN '3'
        WHEN 'O' THEN '4'
        ELSE '9'
    END) AS bloodgroup,
    (CASE UPPER(TRIM(IFNULL(person.bloodrh, '')))
        WHEN '+' THEN '1'
        WHEN 'P' THEN '1'
        WHEN '-' THEN '2'
        WHEN 'N' THEN '2'
        ELSE '9'
    END) AS rhgroup,
    (CASE
        WHEN IF(TRIM(IFNULL(person.nation, '')) != '', LPAD(TRIM(person.nation), 3, '0'), '099') = '099' THEN NULL
        WHEN TRIM(IFNULL(person.intercode, '')) != '' THEN LPAD(TRIM(person.intercode), 2, '0')
        ELSE '99'
    END) AS labor,
    IF(
        IF(TRIM(IFNULL(person.nation, '')) != '', LPAD(TRIM(person.nation), 3, '0'), '099') != '099',
        COALESCE(NULLIF(TRIM(person.passpotnumber), ''), NULLIF(TRIM(person.idcard), '')),
        NULL
    ) AS passport,
    IF(person.typelive IN ('1','2','3','4','5'), person.typelive, '4') AS typelive,
    COALESCE(person.dateupdate, NOW()) AS d_update,
    NULLIF(TRIM(person.telephoneperson), '') AS telephone,
    COALESCE(NULLIF(TRIM(person.mobile), ''), NULLIF(TRIM(person.telephoneperson), '')) AS mobile,
    house.xgis AS xgis,
    house.ygis AS ygis
FROM person
LEFT JOIN house
    ON person.pcucodeperson = house.pcucode
    AND person.hcode = house.hcode
WHERE person.pcucodeperson IS NOT NULL
    AND TRIM(person.pcucodeperson) != ''
    AND person.pid IS NOT NULL
    AND TRIM(CAST(person.pid AS CHAR)) != ''
    AND TRIM(IFNULL(person.fname, '')) != ''
    AND TRIM(IFNULL(person.lname, '')) != ''
    AND person.typelive IN ('1','2','3')
    AND (person.dischargetype = '9' OR person.dischargetype IS NULL OR TRIM(IFNULL(person.dischargetype, '')) = '')
