WITH top_countries AS (
    SELECT ShipCountry
    FROM Orders
    WHERE date(OrderDate) BETWEEN '2017-01-01' AND '2017-12-31'
    GROUP BY ShipCountry
    ORDER BY COUNT(*) DESC
    LIMIT 5
),
averages AS (
    SELECT
        o.ShipCountry,
        s.CompanyName,
        AVG(julianday(date(o.ShippedDate)) - julianday(date(o.OrderDate))) AS days
    FROM Orders AS o
    JOIN Shippers AS s ON o.ShipVia = s.ShipperID
    WHERE date(o.OrderDate) BETWEEN '2017-01-01' AND '2017-12-31'
      AND o.ShipCountry IN (SELECT ShipCountry FROM top_countries)
    GROUP BY o.ShipCountry, s.ShipperID, s.CompanyName
)
SELECT
    a.ShipCountry    AS ship_country,
    a.CompanyName    AS shipper,
    ROUND(a.days, 2) AS avg_days
FROM averages AS a
WHERE a.days = (SELECT MIN(b.days) FROM averages AS b WHERE b.ShipCountry = a.ShipCountry)
ORDER BY ship_country;