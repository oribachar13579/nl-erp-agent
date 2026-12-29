WITH supplier_revenue AS (
    SELECT
        c.CategoryID,
        c.CategoryName,
        s.CompanyName AS supplier,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Orders AS o
    JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    JOIN Products AS p ON p.ProductID = od.ProductID
    JOIN Categories AS c ON c.CategoryID = p.CategoryID
    JOIN Suppliers AS s ON s.SupplierID = p.SupplierID
    WHERE date(o.OrderDate) BETWEEN '2021-01-01' AND '2021-12-31'
    GROUP BY c.CategoryID, c.CategoryName, s.SupplierID, s.CompanyName
),
shares AS (
    SELECT
        CategoryName,
        supplier,
        100.0 * revenue / SUM(revenue) OVER (PARTITION BY CategoryID) AS share
    FROM supplier_revenue
)
SELECT
    CategoryName    AS category,
    supplier,
    ROUND(share, 2) AS share_percent
FROM shares
WHERE share = (SELECT MAX(share) FROM shares);