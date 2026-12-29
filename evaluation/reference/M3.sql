WITH product_revenue AS (
    SELECT
        p.ProductID,
        p.ProductName,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM "Order Details" AS od
    JOIN Orders AS o ON o.OrderID = od.OrderID
    JOIN Products AS p ON p.ProductID = od.ProductID
    WHERE date(o.OrderDate) BETWEEN '2016-01-01' AND '2016-12-31'
    GROUP BY p.ProductID, p.ProductName
),
running AS (
    SELECT
        ProductName,
        revenue,
        SUM(revenue) OVER (ORDER BY revenue DESC, ProductID) - revenue AS before_this,
        SUM(revenue) OVER () AS total
    FROM product_revenue
)
SELECT
    ProductName       AS product_name,
    ROUND(revenue, 2) AS revenue
FROM running
WHERE before_this < total * 0.5
ORDER BY running.revenue DESC;