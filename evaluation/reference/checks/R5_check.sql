SELECT
    c.CategoryName AS category,
    ROUND(SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)), 2) AS revenue,
    (SELECT ROUND(SUM(UnitPrice * Quantity * (1 - Discount)), 2)
     FROM "Order Details"
     WHERE OrderID IN (SELECT OrderID FROM Orders
                       WHERE strftime('%Y-%m', OrderDate) IN ('2023-07', '2023-08', '2023-09'))) AS all_revenue
FROM Orders AS o
JOIN "Order Details" AS od ON od.OrderID = o.OrderID
JOIN Products AS p ON p.ProductID = od.ProductID
JOIN Categories AS c ON c.CategoryID = p.CategoryID
WHERE strftime('%Y-%m', o.OrderDate) IN ('2023-07', '2023-08', '2023-09')
GROUP BY c.CategoryID, c.CategoryName
ORDER BY revenue DESC;