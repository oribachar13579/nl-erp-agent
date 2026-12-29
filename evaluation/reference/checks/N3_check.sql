SELECT
    ShipCountry AS ship_country,
    COUNT(*) AS all_orders,
    SUM(CASE WHEN date(ShippedDate) > date(RequiredDate) THEN 1 ELSE 0 END) AS late,
    SUM(CASE WHEN ShippedDate IS NULL THEN 1 ELSE 0 END) AS not_shipped,
    ROUND(100.0 * SUM(CASE WHEN date(ShippedDate) > date(RequiredDate) THEN 1 ELSE 0 END)
          / COUNT(*), 2) AS late_percent
FROM Orders
WHERE strftime('%Y', OrderDate) = '2020'
GROUP BY ShipCountry
ORDER BY COUNT(*) >= 50 DESC, late_percent DESC;