SELECT
    p.ProductName    AS product_name,
    SUM(od.Quantity) AS units_sold,
    (SELECT SUM(Quantity) FROM "Order Details"
     WHERE OrderID IN (SELECT OrderID FROM Orders
                       WHERE strftime('%Y-%m', OrderDate) = '2023-09')) AS all_units
FROM "Order Details" AS od
JOIN Orders AS o ON o.OrderID = od.OrderID
JOIN Products AS p ON p.ProductID = od.ProductID
WHERE strftime('%Y-%m', o.OrderDate) = '2023-09'
GROUP BY p.ProductID, p.ProductName
ORDER BY units_sold DESC, product_name;