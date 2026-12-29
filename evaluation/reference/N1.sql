WITH category_revenue AS (
    SELECT
        c.CategoryName,
        SUM(CASE WHEN strftime('%Y', o.OrderDate) = '2021'
                 THEN od.UnitPrice * od.Quantity * (1 - od.Discount) ELSE 0 END) AS revenue_2021,
        SUM(CASE WHEN strftime('%Y', o.OrderDate) = '2022'
                 THEN od.UnitPrice * od.Quantity * (1 - od.Discount) ELSE 0 END) AS revenue_2022
    FROM Categories AS c
    JOIN Products AS p ON p.CategoryID = c.CategoryID
    JOIN "Order Details" AS od ON od.ProductID = p.ProductID
    JOIN Orders AS o ON o.OrderID = od.OrderID
    GROUP BY c.CategoryID, c.CategoryName
)
SELECT
    CategoryName AS category,
    ROUND(revenue_2022 - revenue_2021, 2) AS revenue_change
FROM category_revenue
WHERE revenue_2022 < revenue_2021
ORDER BY revenue_2022 - revenue_2021
LIMIT 1;