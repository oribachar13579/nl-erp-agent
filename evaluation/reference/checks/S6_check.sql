SELECT
    ProductName  AS product_name,
    UnitsInStock AS units_in_stock,
    ReorderLevel AS reorder_level,
    Discontinued AS discontinued
FROM Products
WHERE UnitsInStock < ReorderLevel
ORDER BY ProductName;