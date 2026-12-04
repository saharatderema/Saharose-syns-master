SELECT CAST(NULL AS DATETIME) AS D_UPDATE
FROM visitdiagappoint
WHERE NOT EXISTS (
    SELECT 1
    FROM visit
    WHERE visit.pcucode = visitdiagappoint.pcucode
        AND visit.visitno = visitdiagappoint.visitno
)
UNION ALL
SELECT CAST(COALESCE(NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.visitdate, '0000-00-00')) AS DATETIME) AS D_UPDATE
FROM visitdiagappoint
INNER JOIN visit
    ON visit.pcucode = visitdiagappoint.pcucode AND visit.visitno = visitdiagappoint.visitno
WHERE visit.pid IS NOT NULL
    AND visit.visitdate IS NOT NULL
    AND visitdiagappoint.appodate IS NULL
    AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visit.visitdate <= CURDATE()
UNION ALL
SELECT CAST(COALESCE(NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.visitdate, '0000-00-00')) AS DATETIME) AS D_UPDATE
FROM visitepiappoint
INNER JOIN visit
    ON visit.pcucode = visitepiappoint.pcucode AND visit.visitno = visitepiappoint.visitno
INNER JOIN cdrug ON TRIM(visitepiappoint.vaccinecode) = TRIM(cdrug.drugcode)
WHERE visitepiappoint.pid IS NOT NULL
    AND visit.visitdate IS NOT NULL
    AND visitepiappoint.dateappoint IS NOT NULL
    AND (cdrug.files18epiappoint IS NULL OR TRIM(cdrug.files18epiappoint) = '')
    AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visit.visitdate <= CURDATE()
UNION ALL
SELECT CAST(COALESCE(NULLIF(visitfp.dateupdate, '0000-00-00 00:00:00'), NULLIF(visitfp.datefp, '0000-00-00')) AS DATETIME) AS D_UPDATE
FROM visitfp
WHERE visitfp.pid IS NOT NULL
    AND visitfp.datefp IS NOT NULL
    AND visitfp.datedue IS NOT NULL
    AND visitfp.datefp >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visitfp.datefp <= CURDATE()
    AND NOT EXISTS (
        SELECT 1 FROM visit
        WHERE visit.pcucode = visitfp.pcucode AND visit.visitno = visitfp.visitno
    )
UNION ALL
SELECT CAST(COALESCE(NULLIF(visitanc.dateupdate, '0000-00-00 00:00:00'), NULLIF(visitanc.datecheck, '0000-00-00')) AS DATETIME) AS D_UPDATE
FROM visitanc
WHERE visitanc.pid IS NOT NULL
    AND visitanc.datecheck IS NOT NULL
    AND visitanc.dateappointcheck IS NOT NULL
    AND visitanc.datecheck >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visitanc.datecheck <= CURDATE()
    AND NOT EXISTS (
        SELECT 1 FROM visit
        WHERE visit.pcucode = visitanc.pcucode AND visit.visitno = visitanc.visitno
    )
UNION ALL
SELECT CAST(COALESCE(NULLIF(visitancmothercare.dateupdate, '0000-00-00 00:00:00'), NULLIF(visitancmothercare.datecare, '0000-00-00')) AS DATETIME) AS D_UPDATE
FROM visitancmothercare
WHERE visitancmothercare.pid IS NOT NULL
    AND visitancmothercare.datecare IS NOT NULL
    AND visitancmothercare.dateappointcare IS NOT NULL
    AND visitancmothercare.datecare >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visitancmothercare.datecare <= CURDATE()
    AND NOT EXISTS (
        SELECT 1 FROM visit
        WHERE visit.pcucode = visitancmothercare.pcucode AND visit.visitno = visitancmothercare.visitno
    )
