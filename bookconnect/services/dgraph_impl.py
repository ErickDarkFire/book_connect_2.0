from .dgraph_adapter import DgraphAdapter


class PyDgraphAdapter(DgraphAdapter):
    def __init__(self, host, grpc_port):
        self.host = host
        self.grpc_port = grpc_port
        raise NotImplementedError("Dgraph integration pending: Alejandro Ortega implements this class with pydgraph")
