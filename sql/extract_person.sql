SELECT
    p.pcucodeperson,
    p.pid,
    p.hcode,
    p.idcard,
    c.titlecode,
    p.fname,
    p.lname,
    p.birth,
    p.sex,
    p.nation,
    p.religion,
    p.marystatus,
    p.occupa,
    p.bloodgroup,
    p.typelive,
    p.mobile,
    h.hno,
    h.villcode,
    h.xgis,
    h.ygis,
    p.dateupdate AS d_update
FROM person p
LEFT JOIN house h
    ON p.pcucodeperson = h.pcucode
    AND p.hcode = h.hcode
INNER JOIN ctitle c
    ON p.prename = c.titlecode
ORDER BY p.dateupdate, p.pcucodeperson, p.pid;
