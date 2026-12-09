-- PERSON Mapping backup (before v2) 20261209_112748
-- task_code=PERSON id=1 task_name=ข้อมูลประชากรทั้งหมด (Person)
-- district_table=org_person host_staging_table=store_person host_procedure_name=sp_merge_person_v24
-- f43_filename=PERSON.txt is_active=0 sort_order=1
-- old_saved_pk={'sql_sha256': '3ed7b3dbd2c7b418e1160e2f213d168061de9a46d771a0f6103e62d8f0eab3e5', 'columns': ['HOSPCODE', 'PID']}
-- SQL เดิม:
SELECT
    visit.pcucode AS HOSPCODE,23
    visit.pid AS PID,
    visit.visitno AS SEQ,
    DATE_FORMAT(visit.visitdate, '%Y%m%d') AS DATE_SERV,
    '00000' AS CLINIC,
    COALESCE(NULLIF(TRIM(cdrug.chargeitem), ''), '00') AS CHARGEITEM,
    MAX(COALESCE(NULLIF(cdrug.chargelist, ''), '000000')) AS CHARGELIST,
    SUM(visitdrug.unit) AS QUANTITY,
    COALESCE(NULLIF(TRIM(cright.mapright), ''), '9100') AS INSTYPE,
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
    COALESCE(NULLIF(TRIM(cdrug.chargelist), ''), '000000'),
    COALESCE(NULLIF(TRIM(cright.mapright), ''), '9100'),
    visit.money3, visit.moneynoclaim, visit.dateupdate, person.idcard
