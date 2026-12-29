SELECT
    c.CustomerID  AS customer_id,
    c.CompanyName AS company_name,
    ROUND(SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)), 2) AS revenue,
    (SELECT ROUND(SUM(UnitPrice * Quantity * (1 - Discount)), 2)
     FROM "Order Details"
     WHERE OrderID IN (SELECT OrderID FROM Orders
                       WHERE OrderDate >= '2022-10-29'
                         AND OrderDate <  '2023-10-29')) AS all_revenue
FROM Orders AS o
JOIN "Order Details" AS od ON od.OrderID = o.OrderID
JOIN Customers AS c ON c.CustomerID = o.CustomerID
WHERE OrderDate >= '2022-10-29' AND OrderDate < '2023-10-29'
GROUP BY c.CustomerID, c.CompanyName
ORDER BY revenue DESC;