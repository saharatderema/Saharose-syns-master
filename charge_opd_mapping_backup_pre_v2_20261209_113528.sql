-- CHARGE_OPD Mapping backup (before v2) 20261209_113528
-- task_code=CHARGE_OPD id=20 is_active=1
-- old_saved_pk={'sql_sha256': '556bb2d9287a4ed4510afa981d1469776449562d9050a048fa93ee9728e457d2', 'columns': ['HOSPCODE', 'PID', 'SEQ', 'DATE_SERV', 'CHARGELIST']}
-- SQL เดิม (มี INSTYPE เป็น NULL ได้ ทำให้ INSERT พัง):
SELECT
    visit.pcucode AS HOSPCODE,
    visit.pid AS PID,
    visit.visitno AS SEQ,
    DATE_FORMAT(visit.visitdate, '%Y%m%d') AS DATE_SERV,
    '00000' AS CLINIC,
    COALESCE(NULLIF(TRIM(cdrug.chargeitem), ''), '00') AS CHARGEITEM,
    MAX(COALESCE(NULLIF(cdrug.chargelist, ''), '000000')) AS CHARGELIST,
    SUM(visitdrug.unit) AS QUANTITY,
    cright.mapright AS INSTYPE,
    ROUND(COALESCE(visit.money3, 0), 2) AS COST,
    ROUND(COALESCE(SUM(visitdrug.unit * visitdrug.realprice), 0), 2) AS PRICE,
    ROUND(COALESCE(visit.moneynoclaim, 0), 2) AS PAYPRICE,
    CAST(
        GREATEST(
            COALESCE(NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), visit.visitdate),
            COALESCE(MAX(NULLIF(visitdrug.dateupdate, '0000-00-00 00:00:00')), visit.visitdate)
        ) AS DATETIME
    ) AS D_UPDATE,
    person.idcard AS CID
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
GROUP BY
    visit.pcucode, visit.pid, visit.visitno, visit.visitdate,
    COALESCE(NULLIF(TRIM(cdrug.chargeitem), ''), '00'),
    COALESCE(NULLIF(cdrug.chargelist, ''), '000000'),
    cright.mapright, visit.money3, visit.moneynoclaim, visit.dateupdate, person.idcard
