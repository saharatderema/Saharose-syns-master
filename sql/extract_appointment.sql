/* exclusion_report_required */
SELECT
    g.HOSPCODE AS HOSPCODE,
    g.PID AS PID,
    '' AS AN,
    g.SEQ AS SEQ,
    g.DATE_SERV AS DATE_SERV,
    '00000' AS CLINIC,
    CAST(SUBSTRING_INDEX(g.pack, '|', 1) AS DATE) AS APDATE,
    g.APTYPE AS APTYPE,
    NULLIF(SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 2), '|', -1), '') AS APDIAG,
    NULLIF(SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 3), '|', -1), '') AS PROVIDER,
    g.D_UPDATE AS D_UPDATE,
    NULLIF(SUBSTRING_INDEX(g.pack, '|', -1), '') AS CID
FROM (
    SELECT
        src.HOSPCODE, src.PID, src.SEQ, src.DATE_SERV, src.APTYPE,
        MAX(src.D_UPDATE) AS D_UPDATE,
        SUBSTRING_INDEX(
            GROUP_CONCAT(
                CONCAT(src.APDATE, '|', IFNULL(src.APDIAG, ''), '|', IFNULL(src.PROVIDER, ''), '|', IFNULL(src.CID, ''))
                ORDER BY src.D_UPDATE DESC, src.APDATE DESC, IFNULL(src.APDIAG, '') DESC
                SEPARATOR ';'
            ), ';', 1
        ) AS pack
    FROM (
        SELECT
            visitdiagappoint.pcucode AS HOSPCODE,
            visit.pid AS PID,
            visitdiagappoint.visitno AS SEQ,
            visit.visitdate AS DATE_SERV,
            visitdiagappoint.appodate AS APDATE,
            CASE visitdiagappoint.appotype WHEN '1' THEN '151' WHEN '2' THEN '181' ELSE '000' END AS APTYPE,
            REPLACE(visitdiagappoint.diagcode, '.', '') AS APDIAG,
            IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)) AS PROVIDER,
            CAST(COALESCE(NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.visitdate, '0000-00-00')) AS DATETIME) AS D_UPDATE,
            person.idcard AS CID
        FROM visitdiagappoint
        INNER JOIN visit
            ON visit.pcucode = visitdiagappoint.pcucode AND visit.visitno = visitdiagappoint.visitno
        LEFT JOIN `user` ON `user`.pcucode = visit.pcucode AND `user`.username = visit.username
        LEFT JOIN person ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visit.pid
        WHERE visitdiagappoint.pcucode IS NOT NULL
            AND visit.pid IS NOT NULL
            AND visit.visitdate IS NOT NULL
            AND visitdiagappoint.appodate IS NOT NULL
            AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
            AND visit.visitdate <= CURDATE()
        UNION ALL
        SELECT
            visitepiappoint.pcucode,
            visitepiappoint.pid,
            visitepiappoint.visitno,
            visit.visitdate,
            visitepiappoint.dateappoint,
            cdrug.files18epiappoint,
            (
                SELECT MIN(REPLACE(visitdiag.diagcode, '.', ''))
                FROM visitdiag
                WHERE visitdiag.pcucode = visit.pcucode
                    AND visitdiag.visitno = visit.visitno
                    AND LEFT(visitdiag.diagcode, 1) = 'Z'
            ),
            IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)),
            CAST(COALESCE(NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.visitdate, '0000-00-00')) AS DATETIME),
            person.idcard
        FROM visitepiappoint
        INNER JOIN visit
            ON visit.pcucode = visitepiappoint.pcucode AND visit.visitno = visitepiappoint.visitno
        INNER JOIN cdrug ON TRIM(visitepiappoint.vaccinecode) = TRIM(cdrug.drugcode)
        LEFT JOIN `user` ON `user`.pcucode = visit.pcucode AND `user`.username = visit.username
        LEFT JOIN person ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visitepiappoint.pid
        WHERE visitepiappoint.pcucode IS NOT NULL
            AND visitepiappoint.pid IS NOT NULL
            AND visit.visitdate IS NOT NULL
            AND visitepiappoint.dateappoint IS NOT NULL
            AND cdrug.files18epiappoint IS NOT NULL
            AND TRIM(cdrug.files18epiappoint) <> ''
            AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
            AND visit.visitdate <= CURDATE()
        UNION ALL
        SELECT
            visitfp.pcucode,
            visitfp.pid,
            visitfp.visitno,
            visitfp.datefp,
            visitfp.datedue,
            '121',
            'Z301',
            IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)),
            CAST(COALESCE(NULLIF(visitfp.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visitfp.datefp, '0000-00-00')) AS DATETIME),
            person.idcard
        FROM visitfp
        INNER JOIN visit ON visit.pcucode = visitfp.pcucode AND visit.visitno = visitfp.visitno
        LEFT JOIN `user` ON `user`.pcucode = visit.pcucode AND `user`.username = visit.username
        LEFT JOIN person ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visitfp.pid
        WHERE visitfp.pcucode IS NOT NULL
            AND visitfp.pid IS NOT NULL
            AND visitfp.datefp IS NOT NULL
            AND visitfp.datedue IS NOT NULL
            AND visitfp.datefp >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
            AND visitfp.datefp <= CURDATE()
        UNION ALL
        SELECT
            visitanc.pcucode,
            visitanc.pid,
            visitanc.visitno,
            visitanc.datecheck,
            visitanc.dateappointcheck,
            '131',
            'Z348',
            IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)),
            CAST(COALESCE(NULLIF(visitanc.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visitanc.datecheck, '0000-00-00')) AS DATETIME),
            person.idcard
        FROM visitanc
        INNER JOIN visit ON visit.pcucode = visitanc.pcucode AND visit.visitno = visitanc.visitno
        LEFT JOIN `user` ON `user`.pcucode = visit.pcucode AND `user`.username = visit.username
        LEFT JOIN person ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visitanc.pid
        WHERE visitanc.pcucode IS NOT NULL
            AND visitanc.pid IS NOT NULL
            AND visitanc.datecheck IS NOT NULL
            AND visitanc.dateappointcheck IS NOT NULL
            AND visitanc.datecheck >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
            AND visitanc.datecheck <= CURDATE()
        UNION ALL
        SELECT
            visitancmothercare.pcucode,
            visitancmothercare.pid,
            visitancmothercare.visitno,
            visitancmothercare.datecare,
            visitancmothercare.dateappointcare,
            '141',
            'Z39',
            IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)),
            CAST(COALESCE(NULLIF(visitancmothercare.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visitancmothercare.datecare, '0000-00-00')) AS DATETIME),
            person.idcard
        FROM visitancmothercare
        INNER JOIN visit ON visit.pcucode = visitancmothercare.pcucode AND visit.visitno = visitancmothercare.visitno
        LEFT JOIN `user` ON `user`.pcucode = visit.pcucode AND `user`.username = visit.username
        LEFT JOIN person ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visitancmothercare.pid
        WHERE visitancmothercare.pcucode IS NOT NULL
            AND visitancmothercare.pid IS NOT NULL
            AND visitancmothercare.datecare IS NOT NULL
            AND visitancmothercare.dateappointcare IS NOT NULL
            AND visitancmothercare.datecare >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
            AND visitancmothercare.datecare <= CURDATE()
        UNION ALL
        SELECT
            visitnutrition.pcucode,
            visit.pid,
            visitnutrition.visitno,
            visit.visitdate,
            visitnutrition.dateappoint,
            '161',
            'Z099',
            IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)),
            CAST(COALESCE(NULLIF(visitnutrition.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.visitdate, '0000-00-00')) AS DATETIME),
            person.idcard
        FROM visitnutrition
        INNER JOIN visit ON visit.pcucode = visitnutrition.pcucode AND visit.visitno = visitnutrition.visitno
        LEFT JOIN `user` ON `user`.pcucode = visit.pcucode AND `user`.username = visit.username
        LEFT JOIN person ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visit.pid
        WHERE (visit.flagservice = '03' OR visit.flagservice IS NULL OR TRIM(visit.flagservice) = '')
            AND TRIM(visitnutrition.pcucode) <> ''
            AND visit.pid IS NOT NULL
            AND visit.visitdate IS NOT NULL
            AND visitnutrition.dateappoint IS NOT NULL
            AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
            AND visit.visitdate <= CURDATE()
    ) AS src
    GROUP BY src.HOSPCODE, src.PID, src.SEQ, src.DATE_SERV, src.APTYPE
) AS g
ORDER BY D_UPDATE ASC
