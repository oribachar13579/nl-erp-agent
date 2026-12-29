SELECT
    strftime('%Y', OrderDate) AS year,
    COUNT(*) AS all_orders,
    SUM(CASE WHEN date(ShippedDate) >  date(RequiredDate) THEN 1 ELSE 0 END) AS late,
    SUM(CASE WHEN date(ShippedDate) <= date(RequiredDate) THEN 1 ELSE 0 END) AS on_time,
    SUM(CASE WHEN ShippedDate IS NULL THEN 1 ELSE 0 END) AS not_shipped
FROM Orders
WHERE strftime('%Y', OrderDate) IN ('2021', '2022')
GROUP BY strftime('%Y', OrderDate)
ORDER BY year;