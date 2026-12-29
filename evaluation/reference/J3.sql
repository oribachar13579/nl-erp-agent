SELECT
    e.FirstName || ' ' || e.LastName AS employee,
    ROUND(SUM(od.UnitPrice * od.Quantity), 2) AS revenue_before_discount,
    ROUND(SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)), 2) AS revenue_after_discount
FROM Employees AS e
JOIN Orders AS o ON o.EmployeeID = e.EmployeeID
JOIN "Order Details" AS od ON od.OrderID = o.OrderID
WHERE date(o.OrderDate) BETWEEN '2017-01-01' AND '2017-12-31'
GROUP BY e.EmployeeID, e.FirstName, e.LastName
ORDER BY revenue_after_discount DESC;