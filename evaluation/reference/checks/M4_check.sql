WITH order_revenue AS (
    SELECT
        o.OrderID,
        o.EmployeeID,
        (SELECT SUM(UnitPrice * Quantity * (1 - Discount))
         FROM "Order Details"
         WHERE "Order Details".OrderID = o.OrderID) AS revenue
    FROM Orders AS o
    WHERE strftime('%Y', o.OrderDate) = '2021'
)
SELECT
    e.FirstName || ' ' || e.LastName AS employee,
    COUNT(r.OrderID)                 AS order_count,
    (SELECT ROUND(1.0 * COUNT(*) / (SELECT COUNT(*) FROM Employees), 2)
     FROM order_revenue)             AS avg_orders,
    ROUND(SUM(r.revenue), 2)         AS revenue,
    ROUND(AVG(r.revenue), 2)         AS revenue_per_order,
    (SELECT ROUND(AVG(revenue), 2)
     FROM order_revenue)             AS avg_revenue_per_order
FROM Employees AS e
LEFT JOIN order_revenue AS r ON r.EmployeeID = e.EmployeeID
GROUP BY e.EmployeeID, e.FirstName, e.LastName
ORDER BY order_count DESC;