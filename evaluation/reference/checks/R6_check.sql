SELECT
    e.FirstName || ' ' || e.LastName AS employee,
    ROUND(SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)), 2) AS revenue,
    COUNT(DISTINCT o.OrderID) AS order_count
FROM Employees AS e
JOIN Orders AS o ON o.EmployeeID = e.EmployeeID
JOIN "Order Details" AS od ON od.OrderID = o.OrderID
WHERE o.OrderDate >= '2022-10-29' AND o.OrderDate < '2023-10-29'
GROUP BY e.EmployeeID, e.FirstName, e.LastName
ORDER BY revenue DESC;