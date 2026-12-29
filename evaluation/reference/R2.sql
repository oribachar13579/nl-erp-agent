WITH units AS (
    SELECT
        p.ProductID,
        p.ProductName,
        SUM(od.Quantity) AS units_sold
    FROM "Order Details" AS od
    JOIN Orders AS o ON o.OrderID = od.OrderID
    JOIN Products AS p ON p.ProductID = od.ProductID
    WHERE date(o.OrderDate) BETWEEN '2023-09-01' AND '2023-09-30'
    GROUP BY p.ProductID, p.ProductName
),
ranked AS (
    SELECT
        ProductName,
        units_sold,
        RANK() OVER (ORDER BY units_sold DESC) AS position
    FROM units
)
SELECT
    ProductName AS product_name,
    units_sold
FROM ranked
WHERE position <= 5
ORDER BY units_sold DESC, ProductName;