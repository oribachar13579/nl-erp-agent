WITH category_revenue AS (
    SELECT
        c.CategoryName,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Orders AS o
    JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    JOIN Products AS p ON p.ProductID = od.ProductID
    JOIN Categories AS c ON c.CategoryID = p.CategoryID
    WHERE date(o.OrderDate) BETWEEN '2023-07-01' AND '2023-09-30'
    GROUP BY c.CategoryID, c.CategoryName
)
SELECT
    CategoryName      AS category,
    ROUND(revenue, 2) AS revenue
FROM category_revenue
WHERE category_revenue.revenue = (SELECT MAX(revenue) FROM category_revenue);