WITH employee_totals AS (
    SELECT
        e.EmployeeID,
        e.FirstName || ' ' || e.LastName AS employee,
        COUNT(DISTINCT o.OrderID) AS order_count,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Employees AS e
    LEFT JOIN Orders AS o
           ON o.EmployeeID = e.EmployeeID
          AND date(o.OrderDate) BETWEEN '2021-01-01' AND '2021-12-31'
    LEFT JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    GROUP BY e.EmployeeID, e.FirstName, e.LastName
),
averages AS (
    SELECT
        1.0 * SUM(order_count) / COUNT(*)   AS avg_orders,
        1.0 * SUM(revenue) / SUM(order_count) AS avg_revenue_per_order
    FROM employee_totals
)
SELECT
    t.employee,
    t.order_count,
    ROUND(1.0 * t.revenue / t.order_count, 2) AS revenue_per_order
FROM employee_totals AS t
CROSS JOIN averages AS a
WHERE t.order_count > a.avg_orders
  AND 1.0 * t.revenue / t.order_count < a.avg_revenue_per_order
ORDER BY t.order_count DESC, t.employee;