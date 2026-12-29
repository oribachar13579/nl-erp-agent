SELECT
    ROUND(SUM(UnitPrice * Quantity * (1 - Discount)), 2) AS revenue_all_time,
    ROUND(SUM(CASE WHEN OrderID IN (SELECT OrderID FROM Orders
                                    WHERE OrderDate >= '2022-10-29' AND OrderDate < '2023-10-29')
                   THEN UnitPrice * Quantity * (1 - Discount) END), 2) AS revenue_last_year,
    SUM(CASE WHEN OrderID IN (SELECT OrderID FROM Orders
                              WHERE OrderDate >= '2022-10-29' AND OrderDate < '2023-10-29')
             THEN Quantity END) AS units_last_year,
    (SELECT COUNT(*) FROM Orders) AS orders_all_time,
    (SELECT COUNT(*) FROM Orders WHERE strftime('%Y-%m', OrderDate) IN ('2023-07', '2023-08', '2023-09')) AS orders_last_quarter,
    (SELECT COUNT(*) FROM Orders WHERE strftime('%Y-%m', OrderDate) = '2023-09') AS orders_last_month
FROM "Order Details";