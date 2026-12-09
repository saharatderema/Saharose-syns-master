/* exclusion_report_required */
SELECT
    src.HOSPCODE AS HOSPCODE,
    src.PID AS PID,
    CAST(SUBSTRING_INDEX(GROUP_CONCAT(src.SEQ ORDER BY src.D_UPDATE DESC, src.SEQ DESC, src.LABRESULT DESC), ',', 1) AS SIGNED) AS SEQ,
    src.DATE_SERV AS DATE_SERV,
    src.LABTEST AS LABTEST,
    SUBSTRING_INDEX(GROUP_CONCAT(src.LABRESULT ORDER BY src.D_UPDATE DESC, src.SEQ DESC, src.LABRESULT DESC), ',', 1) AS LABRESULT,
    MAX(src.D_UPDATE) AS D_UPDATE,
    MAX(src.CID) AS CID
FROM (
    SELECT
        visit.pcucode AS HOSPCODE,
        visit.pid AS PID,
        visit.visitno AS SEQ,
        visit.visitdate AS DATE_SERV,
        CASE visitlabsugarblood.typetesting
            WHEN '2' THEN IF(visitlabsugarblood.foodsuspend = 0, '01', '02')
            ELSE IF(visitlabsugarblood.foodsuspend = 0, '03', '04')
        END AS LABTEST,
        REPLACE(FORMAT(visitlabsugarblood.sugarnumdigit, 2), ',', '') AS LABRESULT,
        CAST(
            COALESCE(
                NULLIF(visit.dateupdate, '0000-00-00 00:00:00'),
                NULLIF(visit.visitdate, '0000-00-00')
            ) AS DATETIME
        ) AS D_UPDATE,
        person.idcard AS CID
    FROM visitlabsugarblood
    INNER JOIN visit
        ON visit.pcucode = visitlabsugarblood.pcucode
        AND visit.visitno = visitlabsugarblood.visitno
    LEFT JOIN person
        ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visit.pid
    WHERE (visit.flagservice = '03' OR visit.flagservice IS NULL OR TRIM(visit.flagservice) = '')
        AND visit.pcucode IS NOT NULL
        AND visit.pid IS NOT NULL
        AND visit.visitdate IS NOT NULL
        AND visitlabsugarblood.sugarnumdigit IS NOT NULL
        AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
        AND visit.visitdate <= CURDATE()
    UNION ALL
    SELECT
        visitlabchcyhembmsse.pcucodeperson AS HOSPCODE,
        visitlabchcyhembmsse.pid AS PID,
        IF(visit.visitno IS NULL, -45786, visit.visitno) AS SEQ,
        DATE(visitlabchcyhembmsse.datecheck) AS DATE_SERV,
        CASE visitlabchcyhembmsse.labcode
            WHEN 'CH99' THEN '05' WHEN 'CH25' THEN '06' WHEN 'CH07' THEN '07'
            WHEN 'CH14' THEN '08' WHEN 'CH17' THEN '09' WHEN 'CH04' THEN '10'
            WHEN 'CH09' THEN '11' WHEN 'MS01020201' THEN '12' WHEN 'CHc1' THEN '13'
            WHEN 'MS01020202' THEN '14' WHEN 'CHeGFR' THEN '15' WHEN 'HE01020000' THEN '16'
            WHEN 'MSUPCR' THEN '17' WHEN 'CH19' THEN '18' WHEN 'CH13' THEN '19'
            WHEN 'CH18' THEN '20' WHEN 'SEPTH' THEN '21'
        END AS LABTEST,
        IF(
            visitlabchcyhembmsse.labcode = 'MS01020201',
            CASE
                WHEN visitlabchcyhembmsse.labresultdigit < 30 THEN '0.00'
                WHEN visitlabchcyhembmsse.labresultdigit BETWEEN 30 AND 300 THEN '1.00'
                WHEN visitlabchcyhembmsse.labresultdigit > 300 THEN '2.00'
            END,
            REPLACE(FORMAT(visitlabchcyhembmsse.labresultdigit, 2), ',', '')
        ) AS LABRESULT,
        CAST(
            COALESCE(
                NULLIF(visitlabchcyhembmsse.dateupdate, '0000-00-00 00:00:00'),
                NULLIF(visit.dateupdate, '0000-00-00 00:00:00'),
                NULLIF(visitlabchcyhembmsse.datecheck, '0000-00-00')
            ) AS DATETIME
        ) AS D_UPDATE,
        person.idcard AS CID
    FROM visitlabchcyhembmsse
    LEFT JOIN visit
        ON visit.pcucode = visitlabchcyhembmsse.pcucode
        AND visit.visitno = visitlabchcyhembmsse.visitno
    LEFT JOIN person
        ON person.pcucodeperson = visitlabchcyhembmsse.pcucodeperson
        AND person.pid = visitlabchcyhembmsse.pid
    WHERE (visit.flagservice = '03' OR visit.flagservice IS NULL OR TRIM(visit.flagservice) = '')
        AND visitlabchcyhembmsse.pcucodeperson IS NOT NULL
        AND visitlabchcyhembmsse.pid IS NOT NULL
        AND visitlabchcyhembmsse.datecheck IS NOT NULL
        AND visitlabchcyhembmsse.labresultdigit IS NOT NULL
        AND visitlabchcyhembmsse.labcode IN (
            'CH99', 'CH25', 'CH07', 'CH14', 'CH17', 'CH04', 'CH09', 'MS01020201',
            'CHc1', 'MS01020202', 'CHeGFR', 'HE01020000', 'MSUPCR', 'CH19', 'CH13',
            'CH18', 'SEPTH'
        )
        AND visitlabchcyhembmsse.datecheck >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
        AND visitlabchcyhembmsse.datecheck <= CURDATE()
) AS src
GROUP BY src.HOSPCODE, src.PID, src.DATE_SERV, src.LABTEST
ORDER BY D_UPDATE ASC
