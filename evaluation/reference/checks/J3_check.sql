SELECT
    (SELECT COUNT(*) FROM Employees) AS employees,
    ROUND(SUM(UnitPrice * Quantity), 2) AS total_before,
    ROUND(SUM(UnitPrice * Quantity * (1 - Discount)), 2) AS total_after
FROM "Order Details"
WHERE OrderID IN (
    SELECT OrderID FROM Orders WHERE strftime('%Y', OrderDate) = '2017'
);