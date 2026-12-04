SELECT DISTINCT
    visit.pcucode AS HOSPCODE,
    visit.pid AS PID,
    visit.visitno AS SEQ,
    IF(
        visit.visitdate IS NULL OR TRIM(visit.visitdate) = ''
        OR visit.visitdate LIKE '0000-00-00%',
        '', DATE_FORMAT(visit.visitdate, '%Y%m%d')
    ) AS DATE_SERV,
    CASE visitdiag.dxtype
        WHEN '01' THEN '1'
        WHEN '02' THEN '2'
        WHEN '03' THEN '3'
        WHEN '04' THEN '4'
        WHEN '05' THEN '5'
        WHEN '06' THEN '6'
        WHEN '07' THEN '7'
    END AS DIAGTYPE,
    REPLACE(
        IF(
            cdisease.diseasecode IS NULL,
            visitdiag.diagcode,
            IF(cdisease.mapdisease <> '', cdisease.mapdisease, cdisease.diseasecode)
        ),
        '.', ''
    ) AS DIAGCODE,
    '00000' AS CLINIC,
    IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)) AS PROVIDER,
    CAST(
        COALESCE(
            NULLIF(visitdiag.dateupdate, '0000-00-00 00:00:00'),
            NULLIF(visit.dateupdate, '0000-00-00 00:00:00'),
            NULLIF(visit.visitdate, '0000-00-00')
        ) AS DATETIME
    ) AS D_UPDATE,
    p.idcard AS CID
FROM visitdiag
LEFT JOIN cdisease ON visitdiag.diagcode = cdisease.diseasecode
INNER JOIN visit
    ON visitdiag.pcucode = visit.pcucode AND visitdiag.visitno = visit.visitno
LEFT JOIN `user`
    ON visit.pcucode = `user`.pcucode AND visit.username = `user`.username
LEFT JOIN person p
    ON p.pcucodeperson = visit.pcucodeperson AND p.pid = visit.pid
WHERE (visit.flagservice = '03' OR visit.flagservice IS NULL OR TRIM(visit.flagservice) = '')
    AND visit.pcucode IS NOT NULL
    AND visit.pid IS NOT NULL
    AND visit.visitno IS NOT NULL
    AND visit.visitdate IS NOT NULL
    AND visitdiag.dxtype IS NOT NULL
    AND visitdiag.diagcode IS NOT NULL
    AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visit.visitdate <= CURDATE()
ORDER BY visit.pcucode ASC, visit.visitdate DESC, visit.visitno DESC, D_UPDATE
