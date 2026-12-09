SELECT s.dateupdate AS D_UPDATE
FROM f43specialpp s
WHERE s.dateserv >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND s.dateserv <= CURDATE()
    AND NOT EXISTS (
        SELECT 1
        FROM visit v
        WHERE v.pcucode = s.pcucode AND v.visitno = s.visitno
            AND v.pcucodeperson = s.pcucodeperson AND v.pid = s.pid
            AND v.visitdate IS NOT NULL
    )
