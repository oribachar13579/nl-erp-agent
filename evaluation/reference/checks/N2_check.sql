WITH totals AS (
    SELECT
        c.CustomerID,
        c.CompanyName,
        SUM(CASE WHEN strftime('%Y', o.OrderDate) = '2018'
                 THEN od.UnitPrice * od.Quantity * (1 - od.Discount) ELSE 0 END) AS revenue_2018,
        SUM(CASE WHEN strftime('%Y', o.OrderDate) = '2019'
                 THEN od.UnitPrice * od.Quantity * (1 - od.Discount) ELSE 0 END) AS revenue_2019
    FROM Customers AS c
    LEFT JOIN Orders AS o ON o.CustomerID = c.CustomerID
    LEFT JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    GROUP BY c.CustomerID, c.CompanyName
),
positions AS (
    SELECT
        *,
        RANK() OVER (ORDER BY revenue_2018 DESC) AS position_2018,
        RANK() OVER (ORDER BY revenue_2019 DESC) AS position_2019
    FROM totals
)
SELECT
    CustomerID  AS customer_id,
    CompanyName AS company_name,
    ROUND(revenue_2018, 2) AS revenue_2018,
    position_2018,
    ROUND(revenue_2019, 2) AS revenue_2019,
    position_2019
FROM positions
WHERE position_2018 <= 11 OR position_2019 <= 11
ORDER BY position_2018;