SELECT
    CustomerID  AS customer_id,
    CompanyName AS company_name,
    length(CompanyName) AS name_length,
    ContactName AS contact_name,
    Country     AS country
FROM Customers
WHERE CompanyName LIKE '%it%'
ORDER BY name_length, CustomerID;