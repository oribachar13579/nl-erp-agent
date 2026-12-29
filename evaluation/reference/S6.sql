SELECT
    ProductName  AS product_name,
    UnitsInStock AS units_in_stock,
    ReorderLevel AS reorder_level
FROM Products
WHERE UnitsInStock < ReorderLevel
  AND Discontinued = 0
ORDER BY ProductName;