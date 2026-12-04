/* exclusion_report_required */
SELECT DISTINCT
    s.pcucode AS HOSPCODE,
    s.pid AS PID,
    s.visitno AS SEQ,
    s.dateserv AS DATE_SERV,
    s.servplace AS SERVPLACE,
    s.ppspecial AS PPSPECIAL,
    s.ppsplace AS PPSPLACE,
    IF(u.idcard IS NOT NULL, u.idcard, LEFT(v.username, 15)) AS PROVIDER,
    s.dateupdate AS D_UPDATE,
    p.idcard AS CID
FROM f43specialpp s
INNER JOIN visit v
    ON v.pcucode = s.pcucode AND v.visitno = s.visitno
    AND v.pcucodeperson = s.pcucodeperson AND v.pid = s.pid
    AND v.visitdate IS NOT NULL
LEFT JOIN `user` u
    ON u.pcucode = v.pcucode AND u.username = v.username
LEFT JOIN person p
    ON p.pcucodeperson = s.pcucodeperson AND p.pid = s.pid
WHERE s.dateserv >= DATE_SUB(CURDATE(), INTERVAL 5 YEAR)
    AND s.dateserv <= CURDATE()
