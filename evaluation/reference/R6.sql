WITH employee_revenue AS (
    SELECT
        e.FirstName || ' ' || e.LastName AS employee,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Employees AS e
    JOIN Orders AS o ON o.EmployeeID = e.EmployeeID
    JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    WHERE date(o.OrderDate) BETWEEN '2022-10-29' AND '2023-10-28'
    GROUP BY e.EmployeeID, e.FirstName, e.LastName
)
SELECT
    employee,
    ROUND(revenue, 2) AS revenue
FROM employee_revenue
WHERE employee_revenue.revenue = (SELECT MAX(revenue) FROM employee_revenue);