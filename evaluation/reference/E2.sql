SELECT
    ProductID   AS product_id,
    ProductName AS product_name
FROM Products
WHERE ProductName LIKE '%coca%'
   OR ProductName LIKE '%cola%'
   OR ProductName LIKE '%coke%'
ORDER BY ProductName;