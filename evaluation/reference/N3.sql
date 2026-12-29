SELECT
    ShipCountry AS ship_country,
    ROUND(100.0 * SUM(CASE WHEN date(ShippedDate) > date(RequiredDate) THEN 1 ELSE 0 END)
          / COUNT(*), 2) AS late_percent
FROM Orders
WHERE date(OrderDate) BETWEEN '2020-01-01' AND '2020-12-31'
GROUP BY ShipCountry
HAVING COUNT(*) >= 50
ORDER BY 100.0 * SUM(CASE WHEN date(ShippedDate) > date(RequiredDate) THEN 1 ELSE 0 END)
         / COUNT(*) DESC
LIMIT 3;