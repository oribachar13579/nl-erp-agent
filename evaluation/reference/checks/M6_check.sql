WITH order_totals AS (
    SELECT
        OrderID,
        SUM(Quantity) AS units,
        SUM(UnitPrice * Quantity) AS before_discount,
        SUM(UnitPrice * Quantity * (1 - Discount)) AS after_discount
    FROM "Order Details"
    GROUP BY OrderID
)
SELECT
    strftime('%Y', o.OrderDate) AS year,
    COUNT(*) AS all_orders,
    ROUND(AVG(t.units), 2) AS units_per_order,
    ROUND(1.0 * SUM(t.after_discount) / SUM(t.units), 2) AS revenue_per_unit,
    ROUND(100.0 * (1 - 1.0 * SUM(t.after_discount) / SUM(t.before_discount)), 2) AS discount_percent
FROM Orders AS o
LEFT JOIN order_totals AS t ON t.OrderID = o.OrderID
WHERE strftime('%Y', o.OrderDate) IN ('2015', '2016')
GROUP BY strftime('%Y', o.OrderDate)
ORDER BY year;