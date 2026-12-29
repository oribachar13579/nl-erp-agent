SELECT
    ProductName  AS product_name,
    UnitsOnOrder AS units_on_order,
    Discontinued AS discontinued
FROM Products
WHERE Discontinued = 1
ORDER BY ProductName;