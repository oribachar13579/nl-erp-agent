WITH line_revenue AS (
    SELECT
        ProductID,
        UnitPrice * Quantity * (1 - Discount) AS revenue,
        (SELECT strftime('%Y', OrderDate) FROM Orders
         WHERE Orders.OrderID = "Order Details".OrderID) AS year
    FROM "Order Details"
)
SELECT
    c.CategoryName AS category,
    ROUND(SUM(CASE WHEN l.year = '2021' THEN l.revenue ELSE 0 END), 2) AS revenue_2021,
    ROUND(SUM(CASE WHEN l.year = '2022' THEN l.revenue ELSE 0 END), 2) AS revenue_2022,
    ROUND(SUM(CASE WHEN l.year = '2022' THEN l.revenue
                   WHEN l.year = '2021' THEN -l.revenue ELSE 0 END), 2) AS revenue_change,
    (SELECT ROUND(SUM(CASE WHEN year = '2022' THEN revenue
                           WHEN year = '2021' THEN -revenue ELSE 0 END), 2)
     FROM line_revenue) AS company_change
FROM line_revenue AS l
JOIN Products AS p ON p.ProductID = l.ProductID
JOIN Categories AS c ON c.CategoryID = p.CategoryID
GROUP BY c.CategoryID, c.CategoryName
ORDER BY revenue_change;