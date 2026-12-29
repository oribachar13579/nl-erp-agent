WITH years(year) AS (
    VALUES ('2019'), ('2020'), ('2021'), ('2022')
),
order_revenue AS (
    SELECT
        o.CustomerID,
        strftime('%Y', o.OrderDate) AS year,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Orders AS o
    JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    GROUP BY o.CustomerID, strftime('%Y', o.OrderDate)
),
grid AS (
    SELECT
        c.CustomerID,
        c.CompanyName,
        y.year,
        COALESCE(r.revenue, 0) AS revenue
    FROM Customers AS c
    CROSS JOIN years AS y
    LEFT JOIN order_revenue AS r ON r.CustomerID = c.CustomerID AND r.year = y.year
),
compared AS (
    SELECT
        *,
        revenue < LAG(revenue) OVER (PARTITION BY CustomerID ORDER BY year) AS fell
    FROM grid
)
SELECT
    CustomerID  AS customer_id,
    CompanyName AS company_name,
    SUM(fell)   AS years_fell,
    ROUND(SUM(CASE WHEN year = '2019' THEN revenue END), 2) AS revenue_2019,
    ROUND(SUM(CASE WHEN year = '2020' THEN revenue END), 2) AS revenue_2020,
    ROUND(SUM(CASE WHEN year = '2021' THEN revenue END), 2) AS revenue_2021,
    ROUND(SUM(CASE WHEN year = '2022' THEN revenue END), 2) AS revenue_2022
FROM compared
GROUP BY CustomerID, CompanyName
ORDER BY years_fell DESC, customer_id;