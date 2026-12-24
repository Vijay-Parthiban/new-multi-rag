CREATE TABLE sql_inventory (
    product VARCHAR(100),
    warehouse VARCHAR(50),
    units_in_stock INT,
    reorder_level INT
);
INSERT INTO sql_inventory VALUES ('Widget A', 'North Hub', 120, 30);
INSERT INTO sql_inventory VALUES ('Widget B', 'North Hub', 80, 25);
INSERT INTO sql_inventory VALUES ('Gadget C', 'South Hub', 65, 20);
INSERT INTO sql_inventory VALUES ('Gadget D', 'South Hub', 40, 15);
INSERT INTO sql_inventory VALUES ('Widget A', 'East Hub', 15, 30);
