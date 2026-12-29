WITH customer_revenue AS (
    SELECT
        c.CustomerID,
        c.CompanyName,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Orders AS o
    JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    JOIN Customers AS c ON c.CustomerID = o.CustomerID
    WHERE date(o.OrderDate) BETWEEN '2022-10-29' AND '2023-10-28'
    GROUP BY c.CustomerID, c.CompanyName
),
ranked AS (
    SELECT
        CustomerID,
        CompanyName,
        revenue,
        RANK() OVER (ORDER BY revenue DESC) AS position
    FROM customer_revenue
)
SELECT
    CustomerID        AS customer_id,
    CompanyName       AS company_name,
    ROUND(revenue, 2) AS revenue
FROM ranked
WHERE position <= 5
ORDER BY ranked.revenue DESC;