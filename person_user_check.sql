SELECT DISTINCT
    person.pcucodeperson AS HOSPCODE,
    NULLIF(TRIM(person.idcard), '') AS CID,
    person.pid AS PID,
    person.hcode AS HID,
    (CASE
        WHEN person.prename IN ('001','1','นาย') THEN '001'
        WHEN person.prename IN ('002','2','นางสาว','น.ส.') THEN '002'
        WHEN person.prename IN ('003','3','นาง') THEN '003'
        WHEN person.prename IN ('004','4','เด็กชาย','ด.ช.') THEN '004'
        WHEN person.prename IN ('005','5','เด็กหญิง','ด.ญ.') THEN '005'
        WHEN TRIM(IFNULL(person.prename, '')) != '' THEN LPAD(TRIM(person.prename), 3, '0')
        ELSE '999'
    END) AS PRENAME,
    TRIM(person.fname) AS NAME,
    TRIM(person.lname) AS LNAME,
    person.pid AS HN,
    IF(person.sex IN ('1','2'), person.sex, '1') AS SEX,
    IF(person.birth IS NULL OR CAST(person.birth AS CHAR) = '0000-00-00', CAST(NULL AS DATE), DATE_FORMAT(person.birth, '%Y%m%d')) AS BIRTH,
TIMESTAMPDIFF(year,birth,CURDATE())as age,
TIMESTAMPDIFF(YEAR, birth, CURDATE()) AS years,
TIMESTAMPDIFF(MONTH, birth, CURDATE()) % 12 AS months,
DATEDIFF(CURDATE(), DATE_ADD(birth, INTERVAL TIMESTAMPDIFF(MONTH, birth, CURDATE()) MONTH)) AS days,
    (CASE person.marystatus
        WHEN '1' THEN '1'
        WHEN '2' THEN '2'
        WHEN '3' THEN '3'
        WHEN '4' THEN '4'
        WHEN '5' THEN '5'
        WHEN '6' THEN '6'
        ELSE '9'
    END) AS MSTATUS,
    IF(TRIM(IFNULL(person.occupa, '')) != '', LPAD(TRIM(person.occupa), 3, '0'), '000') AS OCCUPATION_OLD,
    IF(TRIM(IFNULL(person.occupa, '')) != '', LPAD(TRIM(person.occupa), 4, '0'), '9999') AS OCCUPATION_NEW,
    IF(TRIM(IFNULL(person.origin, '')) != '', LPAD(TRIM(person.origin), 3, '0'), '099') AS RACE,
    IF(TRIM(IFNULL(person.nation, '')) != '', LPAD(TRIM(person.nation), 3, '0'), '099') AS NATION,
    IF(TRIM(IFNULL(person.religion, '')) != '', LPAD(TRIM(person.religion), 2, '0'), '99') AS RELIGION,
    IF(TRIM(IFNULL(person.educate, '')) != '', LPAD(TRIM(person.educate), 2, '0'), '99') AS EDUCATION,
    IF(person.familyposition IN ('1','2'), person.familyposition, '2') AS FSTATUS,
    NULLIF(TRIM(person.fatherid), '') AS FATHER,
    NULLIF(TRIM(person.motherid), '') AS MOTHER,
    NULLIF(TRIM(person.mateid), '') AS COUPLE,
    (CASE
        WHEN person.typelive IN ('1','2','3','4','5') THEN person.typelive
        ELSE '9'
    END) AS VSTATUS,
    IF(person.datein IS NULL OR CAST(person.datein AS CHAR) = '0000-00-00', CAST(NULL AS DATE), DATE_FORMAT(person.datein, '%Y%m%d')) AS MOVEIN,
    (CASE person.dischargetype
        WHEN '1' THEN '1'
        WHEN '2' THEN '2'
        WHEN '3' THEN '3'
        WHEN '9' THEN '9'
        ELSE '9'
    END) AS DISCHARGE,
    IF(person.dischargedate IS NULL OR CAST(person.dischargedate AS CHAR) = '0000-00-00', CAST(NULL AS DATE), DATE_FORMAT(person.dischargedate, '%Y%m%d')) AS DDISCHARGE,
    (CASE UPPER(TRIM(IFNULL(person.bloodgroup, '')))
        WHEN 'A' THEN '1'
        WHEN 'B' THEN '2'
        WHEN 'AB' THEN '3'
        WHEN 'O' THEN '4'
        ELSE '9'
    END) AS ABOGROUP,
    (CASE UPPER(TRIM(IFNULL(person.bloodrh, '')))
        WHEN '+' THEN '1'
        WHEN 'P' THEN '1'
        WHEN '-' THEN '2'
        WHEN 'N' THEN '2'
        ELSE '9'
    END) AS RHGROUP,
    (CASE
        WHEN IF(TRIM(IFNULL(person.nation, '')) != '', LPAD(TRIM(person.nation), 3, '0'), '099') = '099' THEN NULL
        WHEN TRIM(IFNULL(person.intercode, '')) != '' THEN LPAD(TRIM(person.intercode), 2, '0')
        ELSE '99'
    END) AS LABOR,
    IF(
        IF(TRIM(IFNULL(person.nation, '')) != '', LPAD(TRIM(person.nation), 3, '0'), '099') != '099',
        NULLIF(TRIM(person.idcard), ''),
        NULL
    ) AS PASSPORT,
    IF(person.typelive IN ('1','2','3','4','5'), person.typelive, '4') AS TYPEAREA,
    DATE_FORMAT(COALESCE(person.dateupdate, NOW()), '%Y%m%d%H%i%s') AS D_UPDATE,
    NULLIF(TRIM(person.telephoneperson), '') AS TELEPHONE,
    COALESCE(NULLIF(TRIM(person.mobile), ''), NULLIF(TRIM(person.telephoneperson), '')) AS MOBILE,
    house.xgis,
    house.ygis
FROM person
LEFT JOIN house
    ON person.pcucodeperson = house.pcucode
    AND person.hcode = house.hcode
WHERE person.pcucodeperson IS NOT NULL
    AND person.pid IS NOT NULL
    AND TRIM(IFNULL(person.fname, '')) != ''
and person.typelive IN ('1','2','3')
    AND person.dischargetype = '9';
    AND TRIM(IFNULL(person.lname, '')) != ''
ORDER BY COALESCE(person.dateupdate, NOW()) DESC;
