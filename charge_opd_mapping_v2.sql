SELECT
    visit.pcucode AS hospcode,
    visit.pid AS pid,
    visit.visitno AS seq,
    IF(visit.visitdate = '0000-00-00', CAST(NULL AS DATE), visit.visitdate) AS date_serv,
    '00000' AS clinic,
    COALESCE(NULLIF(TRIM(cdrug.chargeitem), ''), '00') AS chargeitem,
    MAX(COALESCE(NULLIF(cdrug.chargelist, ''), '000000')) AS chargelist,
    SUM(visitdrug.unit) AS quantity,
    COALESCE(NULLIF(TRIM(cright.mapright), ''), '00000') AS instype,
    ROUND(COALESCE(visit.money3, 0), 2) AS cost,
    ROUND(COALESCE(SUM(visitdrug.unit * visitdrug.realprice), 0), 2) AS price,
    ROUND(COALESCE(visit.moneynoclaim, 0), 2) AS payprice,
    CAST(
        GREATEST(
            COALESCE(NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), visit.visitdate),
            COALESCE(MAX(NULLIF(visitdrug.dateupdate, '0000-00-00 00:00:00')), visit.visitdate)
        ) AS DATETIME
    ) AS d_update,
    person.idcard AS cid
FROM visit
INNER JOIN visitdrug
    ON visitdrug.pcucode = visit.pcucode AND visitdrug.visitno = visit.visitno
LEFT JOIN cdrug ON visitdrug.drugcode = cdrug.drugcode
LEFT JOIN cright ON visit.rightcode = cright.rightcode
LEFT JOIN person
    ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visit.pid
WHERE visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visit.visitdate <= CURDATE()
    AND (visit.flagservice = '03' OR visit.flagservice IS NULL OR TRIM(visit.flagservice) = '')
    AND visit.visitdate <> '0000-00-00'
GROUP BY
    visit.pcucode, visit.pid, visit.visitno, visit.visitdate,
    COALESCE(NULLIF(TRIM(cdrug.chargeitem), ''), '00'),
    COALESCE(NULLIF(cdrug.chargelist, ''), '000000'),
    COALESCE(NULLIF(TRIM(cright.mapright), ''), '00000'),
    visit.money3, visit.moneynoclaim, visit.dateupdate, person.idcard
