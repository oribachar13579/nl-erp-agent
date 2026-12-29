SELECT
    (SELECT COUNT(*) FROM Customers) AS all_customers,
    COUNT(*)                         AS all_orders,
    SUM(CustomerID IS NULL
        OR CustomerID NOT IN (SELECT CustomerID FROM Customers)) AS orders_without_customer,
    date(MAX(OrderDate))             AS latest_order
FROM Orders;