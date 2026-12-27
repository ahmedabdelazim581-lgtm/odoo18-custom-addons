{
    "name": "MRP Shortage Smart Button",
    "version": "18.0.1.0.0",
    "category": "Manufacturing",
    "summary": "Detect zero-stock manufactured components on MO and trigger child MOs",
    "depends": ["mrp", "stock"],
    "data": [
        "views/mrp_production_views.xml",
    ],
    "installable": True,
    "application": False,
}