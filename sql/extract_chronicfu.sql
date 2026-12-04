/* exclusion_report_required */
SELECT
    g.HOSPCODE AS HOSPCODE,
    g.PID AS PID,
    g.SEQ AS SEQ,
    g.DATE_SERV AS DATE_SERV,
    CAST(SUBSTRING_INDEX(g.pack, '|', 1) AS DECIMAL(10,1)) AS WEIGHT,
    CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 2), '|', -1) AS DECIMAL(10,0)) AS HEIGHT,
    CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 3), '|', -1) AS DECIMAL(10,2)) AS WAIST_CM,
    CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 4), '|', -1) AS DECIMAL(10,0)) AS SBP,
    CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 5), '|', -1) AS DECIMAL(10,0)) AS DBP,
    SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 6), '|', -1) AS FOOT,
    SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 7), '|', -1) AS RETINA,
    NULLIF(SUBSTRING_INDEX(SUBSTRING_INDEX(g.pack, '|', 8), '|', -1), '') AS PROVIDER,
    g.D_UPDATE AS D_UPDATE,
    NULLIF(SUBSTRING_INDEX(g.pack, '|', -1), '') AS CID
FROM (
    SELECT
        src.HOSPCODE, src.PID, src.DATE_SERV,
        MAX(src.D_UPDATE) AS D_UPDATE,
        CAST(SUBSTRING_INDEX(GROUP_CONCAT(src.SEQ ORDER BY src.D_UPDATE DESC, src.SEQ DESC SEPARATOR ','), ',', 1) AS SIGNED) AS SEQ,
        SUBSTRING_INDEX(
            GROUP_CONCAT(
                CONCAT_WS('|', src.WEIGHT, src.HEIGHT, src.WAIST_CM, src.SBP, src.DBP, src.FOOT, src.RETINA, IFNULL(src.PROVIDER, ''), IFNULL(src.CID, ''))
                ORDER BY src.D_UPDATE DESC, src.SEQ DESC
                SEPARATOR ';'
            ), ';', 1
        ) AS pack
    FROM (
        SELECT
            visit.pcucode AS HOSPCODE,
            visit.pid AS PID,
            visit.visitno AS SEQ,
            visit.visitdate AS DATE_SERV,
            ROUND(visit.weight, 1) AS WEIGHT,
            ROUND(visit.height, 0) AS HEIGHT,
            ROUND(visit.waist, 2) AS WAIST_CM,
            CAST(SUBSTRING_INDEX(TRIM(visit.pressure), '/', 1) AS UNSIGNED) AS SBP,
            CAST(SUBSTRING_INDEX(TRIM(visit.pressure), '/', -1) AS UNSIGNED) AS DBP,
            IF(ncdservice.examfoot IS NULL OR TRIM(ncdservice.examfoot) = '', '2', IF(ncdservice.examfoot = '0', '1', '3')) AS FOOT,
            CASE ncdservice.eyeopthalmoscope
                WHEN '1' THEN '1' WHEN '2' THEN '2' WHEN '3' THEN '3' WHEN '4' THEN '4' WHEN '9' THEN '8'
                ELSE '9'
            END AS RETINA,
            IF(`user`.idcard IS NOT NULL, `user`.idcard, LEFT(visit.username, 15)) AS PROVIDER,
            CAST(COALESCE(NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.visitdate, '0000-00-00')) AS DATETIME) AS D_UPDATE,
            person.idcard AS CID
        FROM visit
        INNER JOIN ncdservice
            ON visit.pcucode = ncdservice.pcucode AND visit.visitno = ncdservice.seq
        LEFT JOIN `user` ON `user`.pcucode = visit.pcucode AND `user`.username = visit.username
        LEFT JOIN person ON person.pcucodeperson = visit.pcucodeperson AND person.pid = visit.pid
        WHERE EXISTS (
                SELECT 1 FROM personchronic
                WHERE personchronic.pcucodeperson = visit.pcucodeperson
                    AND personchronic.pid = visit.pid
                    AND (
                        LEFT(personchronic.chroniccode, 3) BETWEEN 'E10' AND 'E14'
                        OR LEFT(personchronic.chroniccode, 3) BETWEEN 'I10' AND 'I15'
                    )
            )
            AND visit.pcucode IS NOT NULL
            AND visit.pid IS NOT NULL
            AND visit.visitdate IS NOT NULL
            AND visit.weight IS NOT NULL
            AND visit.height IS NOT NULL
            AND visit.waist IS NOT NULL
            AND TRIM(visit.pressure) REGEXP '^[0-9]+/[0-9]+$'
            AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
            AND visit.visitdate <= CURDATE()
    ) AS src
    GROUP BY src.HOSPCODE, src.PID, src.DATE_SERV
) AS g
ORDER BY D_UPDATE ASC
