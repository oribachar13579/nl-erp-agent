SELECT
    o.ShipCountry AS ship_country,
    (SELECT COUNT(*) FROM Orders AS x
     WHERE x.ShipCountry = o.ShipCountry
       AND strftime('%Y', x.OrderDate) = '2017') AS country_orders,
    s.CompanyName AS shipper,
    COUNT(o.ShippedDate) AS shipped_orders,
    SUM(julianday(date(o.ShippedDate)) - julianday(date(o.OrderDate))) AS total_days,
    ROUND(AVG(julianday(date(o.ShippedDate)) - julianday(date(o.OrderDate))), 2) AS avg_days
FROM Orders AS o
JOIN Shippers AS s ON o.ShipVia = s.ShipperID
WHERE strftime('%Y', o.OrderDate) = '2017'
GROUP BY o.ShipCountry, s.ShipperID, s.CompanyName
ORDER BY country_orders DESC, ship_country, avg_days;