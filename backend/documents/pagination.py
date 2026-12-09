"""Pagination DRF partagée par toutes les vues de liste."""

from rest_framework.pagination import PageNumberPagination


class StandardPagination(PageNumberPagination):
    """
    Réponse du type :
    {
        "count": 42, "next": "...?page=3", "previous": "...?page=1",
        "page": 2, "page_size": 20, "num_pages": 3, "results": [...]
    }

    `page_size` est borné à 100 pour éviter qu'un client ne demande la base
    entière en une requête.
    """

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_paginated_response(self, data):
        from rest_framework.response import Response

        return Response(
            {
                "count": self.page.paginator.count,
                "next": self.get_next_link(),
                "previous": self.get_previous_link(),
                "page": self.page.number,
                "page_size": self.get_page_size(self.request),
                "num_pages": self.page.paginator.num_pages,
                "results": data,
            }
        )
