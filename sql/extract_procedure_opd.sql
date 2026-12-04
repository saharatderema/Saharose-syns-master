/* exclusion_report_required */
SELECT DISTINCT
    visit.pcucode AS HOSPCODE,
    visit.pid AS PID,
    visit.visitno AS SEQ,
    DATE_FORMAT(visit.visitdate, '%Y%m%d') AS DATE_SERV,
    '00000' AS CLINIC,
    REPLACE(cdrug.drugcode, '-', '') AS PROCEDCODE,
    COALESCE(visitdrug.realprice, 0) AS SERVICEPRICE,
    IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)) AS PROVIDER,
    CAST(
        COALESCE(
            NULLIF(visitdrug.dateupdate, '0000-00-00 00:00:00'),
            NULLIF(visit.dateupdate, '0000-00-00 00:00:00'),
            NULLIF(visit.visitdate, '0000-00-00')
        ) AS DATETIME
    ) AS D_UPDATE,
    person.idcard AS CID
FROM visit
INNER JOIN visitdrug
    ON visit.pcucode = visitdrug.pcucode AND visit.visitno = visitdrug.visitno
INNER JOIN cdrug
    ON visitdrug.drugcode = cdrug.drugcode AND cdrug.drugtype = '02'
LEFT JOIN `user`
    ON visit.pcucode = `user`.pcucode AND visit.username = `user`.username
LEFT JOIN person
    ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visit.pid
WHERE visit.flagservice = '03'
    AND visit.pcucode IS NOT NULL
    AND visit.pid IS NOT NULL
    AND visit.visitno IS NOT NULL
    AND visit.visitdate IS NOT NULL
    AND cdrug.drugcode IS NOT NULL
    AND CHAR_LENGTH(REPLACE(cdrug.drugcode, '-', '')) <= 7
    AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visit.visitdate <= CURDATE()
ORDER BY visit.pcucode ASC, visit.visitdate DESC, visit.visitno DESC
