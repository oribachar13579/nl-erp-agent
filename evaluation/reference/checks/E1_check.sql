SELECT
    CustomerID  AS customer_id,
    CompanyName AS company_name,
    ContactName AS contact_name,
    (SELECT COUNT(*) FROM Orders
     WHERE Orders.CustomerID = Customers.CustomerID) AS order_count
FROM Customers
WHERE CompanyName LIKE '%Alfred%'
   OR CompanyName LIKE '%kiste%'
   OR ContactName LIKE '%Alfred%';