SELECT
    strftime('%Y', o.OrderDate) AS year,
    COUNT(DISTINCT o.OrderID)   AS order_count,
    ROUND(SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)), 2) AS revenue,
    ROUND(1.0 * SUM(od.UnitPrice * od.Quantity * (1 - od.Discount))
          / COUNT(DISTINCT o.OrderID), 2) AS avg_order_value
FROM Orders AS o
JOIN "Order Details" AS od ON od.OrderID = o.OrderID
WHERE date(o.OrderDate) BETWEEN '2015-01-01' AND '2016-12-31'
GROUP BY strftime('%Y', o.OrderDate)
ORDER BY year;