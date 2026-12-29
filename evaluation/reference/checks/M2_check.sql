WITH line_revenue AS (
    SELECT
        ProductID,
        UnitPrice * Quantity * (1 - Discount) AS revenue
    FROM "Order Details"
    WHERE OrderID IN (SELECT OrderID FROM Orders WHERE strftime('%Y', OrderDate) = '2021')
),
category_total AS (
    SELECT p.CategoryID, SUM(l.revenue) AS total
    FROM line_revenue AS l
    JOIN Products AS p ON p.ProductID = l.ProductID
    GROUP BY p.CategoryID
)
SELECT
    c.CategoryName AS category,
    s.CompanyName  AS supplier,
    ROUND(SUM(l.revenue), 2) AS revenue,
    ROUND(t.total, 2)        AS category_revenue,
    ROUND(100.0 * SUM(l.revenue) / t.total, 2) AS share_percent
FROM line_revenue AS l
JOIN Products AS p ON p.ProductID = l.ProductID
JOIN Categories AS c ON c.CategoryID = p.CategoryID
JOIN Suppliers AS s ON s.SupplierID = p.SupplierID
JOIN category_total AS t ON t.CategoryID = p.CategoryID
GROUP BY c.CategoryID, c.CategoryName, s.SupplierID, s.CompanyName, t.total
ORDER BY share_percent DESC;