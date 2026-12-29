SELECT
    strftime('%Y', OrderDate) AS year,
    ROUND(100.0 * SUM(CASE WHEN date(ShippedDate) > date(RequiredDate) THEN 1 ELSE 0 END)
          / COUNT(*), 2) AS late_percent
FROM Orders
WHERE date(OrderDate) BETWEEN '2021-01-01' AND '2022-12-31'
GROUP BY strftime('%Y', OrderDate)
ORDER BY year;