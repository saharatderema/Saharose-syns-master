SELECT DISTINCT
    visit.pcucode AS HOSPCODE,
    visit.pid AS PID,
    visit.visitno AS SEQ,
    DATE_FORMAT(visit.visitdate, '%Y%m%d') AS DATE_SERV,
    '00000' AS CLINIC,
    IF(
        cdrug.drugcode24 IS NOT NULL AND cdrug.drugcode24 <> ''
        AND LENGTH(cdrug.drugcode24) = 24,
        cdrug.drugcode24,
        IF(LENGTH(cdrug.drugcode) = 19, CONCAT(cdrug.drugcode, '00000'), cdrug.drugcode)
    ) AS DIDSTD,
    IF(cdrug.drugname IS NULL OR cdrug.drugname = '', '', cdrug.drugname) AS DNAME,
    visitdrug.unit AS AMOUNT,
    NULL AS UNIT,
    IF(
        cdrugstd.unit IS NOT NULL AND cdrugstd.unit <> '',
        cdrugstd.unit,
        IF(cdrug.pack IS NOT NULL AND cdrug.pack <> '', cdrug.pack, '')
    ) AS UNIT_PACKING,
    COALESCE(visitdrug.realprice, 0) AS DRUGPRICE,
    COALESCE(visitdrug.costprice, 0) AS DRUGCOST,
    IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visitdrug.doctor1, 15)) AS PROVIDER,
    CAST(
        COALESCE(
            NULLIF(visitdrug.dateupdate, '0000-00-00 00:00:00'),
            NULLIF(visit.dateupdate, '0000-00-00 00:00:00'),
            NULLIF(visit.visitdate, '0000-00-00')
        ) AS DATETIME
    ) AS D_UPDATE,
    person.idcard AS CID
FROM visitdrug
INNER JOIN visit
    ON visitdrug.pcucode = visit.pcucode AND visitdrug.visitno = visit.visitno
LEFT JOIN `user`
    ON visitdrug.pcucode = `user`.pcucode AND visitdrug.doctor1 = `user`.username
INNER JOIN cdrug
    ON visitdrug.drugcode = cdrug.drugcode AND cdrug.drugtype IN ('01', '10')
LEFT JOIN _tmpdbregister cdrugstd ON cdrug.tcode = cdrugstd.tcode
LEFT JOIN person
    ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visit.pid
WHERE visit.flagservice = '03'
    AND (cdrug.drugcode IS NOT NULL OR TRIM(cdrug.drugcode) <> '')
    AND visitdrug.pcucode IS NOT NULL
    AND visit.pid IS NOT NULL
    AND visit.visitno IS NOT NULL
    AND visit.visitdate IS NOT NULL
    AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visit.visitdate <= CURDATE()
ORDER BY visit.pcucode ASC, visit.visitdate DESC, visit.visitno DESC
