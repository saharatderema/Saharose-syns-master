SELECT CAST(NULL AS DATETIME) AS D_UPDATE
FROM visitlabsugarblood
WHERE NOT EXISTS (
    SELECT 1
    FROM visit
    WHERE visit.pcucode = visitlabsugarblood.pcucode
        AND visit.visitno = visitlabsugarblood.visitno
        AND visit.pid IS NOT NULL
        AND visit.visitdate IS NOT NULL
)
UNION ALL
SELECT CAST(
    COALESCE(
        NULLIF(visit.dateupdate, '0000-00-00 00:00:00'),
        NULLIF(visit.visitdate, '0000-00-00')
    ) AS DATETIME
) AS D_UPDATE
FROM visitlabsugarblood
INNER JOIN visit
    ON visit.pcucode = visitlabsugarblood.pcucode
    AND visit.visitno = visitlabsugarblood.visitno
WHERE (visit.flagservice = '03' OR visit.flagservice IS NULL OR TRIM(visit.flagservice) = '')
    AND visit.pid IS NOT NULL
    AND visit.visitdate IS NOT NULL
    AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visit.visitdate <= CURDATE()
    AND visitlabsugarblood.sugarnumdigit IS NULL
UNION ALL
SELECT CAST(
    COALESCE(
        NULLIF(visitlabchcyhembmsse.dateupdate, '0000-00-00 00:00:00'),
        NULLIF(visit.dateupdate, '0000-00-00 00:00:00'),
        NULLIF(visitlabchcyhembmsse.datecheck, '0000-00-00')
    ) AS DATETIME
) AS D_UPDATE
FROM visitlabchcyhembmsse
LEFT JOIN visit
    ON visit.pcucode = visitlabchcyhembmsse.pcucode
    AND visit.visitno = visitlabchcyhembmsse.visitno
WHERE (visit.flagservice = '03' OR visit.flagservice IS NULL OR TRIM(visit.flagservice) = '')
    AND visitlabchcyhembmsse.pcucodeperson IS NOT NULL
    AND visitlabchcyhembmsse.pid IS NOT NULL
    AND visitlabchcyhembmsse.datecheck IS NOT NULL
    AND visitlabchcyhembmsse.labresultdigit IS NULL
    AND visitlabchcyhembmsse.labcode IN (
        'CH99', 'CH25', 'CH07', 'CH14', 'CH17', 'CH04', 'CH09', 'MS01020201',
        'CHc1', 'MS01020202', 'CHeGFR', 'HE01020000', 'MSUPCR', 'CH19', 'CH13',
        'CH18', 'SEPTH'
    )
    AND visitlabchcyhembmsse.datecheck >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visitlabchcyhembmsse.datecheck <= CURDATE()
