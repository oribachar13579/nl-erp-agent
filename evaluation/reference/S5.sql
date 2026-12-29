SELECT
    ProductName  AS product_name,
    UnitsOnOrder AS units_on_order
FROM Products
WHERE Discontinued = 1
  AND UnitsOnOrder > 0
ORDER BY ProductName;