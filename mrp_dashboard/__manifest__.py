{
    "name": "Manufacturing Dashboard",
    "version": "1.1.0",
    "category": "Manufacturing",
    "summary": "Open orders progress, scrap analysis and top components",
    "depends": ["mrp"],
    "data": ["views/menu.xml"],
    "assets": {
        "web.assets_backend": ["mrp_dashboard/static/src/*"],
    },
    "license": "LGPL-3",
    "installable": True,
}
