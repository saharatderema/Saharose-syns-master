SELECT CAST(COALESCE(NULLIF(visit.dateupdate, '0000-00-00 00:00:00'), NULLIF(visit.visitdate, '0000-00-00')) AS DATETIME) AS D_UPDATE
FROM visit
INNER JOIN ncdservice
    ON visit.pcucode = ncdservice.pcucode AND visit.visitno = ncdservice.seq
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
    AND visit.visitdate >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND visit.visitdate <= CURDATE()
    AND (
        visit.weight IS NULL
        OR visit.height IS NULL
        OR visit.waist IS NULL
        OR visit.pressure IS NULL
        OR TRIM(visit.pressure) NOT REGEXP '^[0-9]+/[0-9]+$'
    )
