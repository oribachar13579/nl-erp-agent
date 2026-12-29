WITH product_revenue AS (
    SELECT
        p.ProductID,
        p.ProductName,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM "Order Details" AS od
    JOIN Orders AS o ON o.OrderID = od.OrderID
    JOIN Products AS p ON p.ProductID = od.ProductID
    WHERE strftime('%Y', o.OrderDate) = '2016'
    GROUP BY p.ProductID, p.ProductName
),
year_total AS (
    SELECT SUM(UnitPrice * Quantity * (1 - Discount)) AS total
    FROM "Order Details"
    WHERE OrderID IN (SELECT OrderID FROM Orders WHERE strftime('%Y', OrderDate) = '2016')
)
SELECT
    ROW_NUMBER() OVER (ORDER BY revenue DESC, ProductID) AS position,
    ProductName AS product_name,
    ROUND(revenue, 2) AS revenue,
    ROUND(100.0 * SUM(revenue) OVER (ORDER BY revenue DESC, ProductID) / total, 2) AS running_percent
FROM product_revenue, year_total
ORDER BY position;