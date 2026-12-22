"""Explicit operator bindings; customer input cannot choose impersonation targets."""

from fpmeasure.connectors.google_play_download import GooglePlayDownloader, DownloadError


class ManagedPlayReaders:
    def __init__(self, operator_info, operator_project, bindings, *,
                 downloader_factory=GooglePlayDownloader.for_managed_reader):
        if not isinstance(bindings, list) or not 1 <= len(bindings) <= 1000:
            raise DownloadError("configuration")
        self._readers = {}
        self._operator = operator_info, operator_project
        for binding in bindings:
            if not isinstance(binding, dict) or set(binding) != {
                "workspace", "product_id", "source_id", "bucket", "target_email"
            } or any(not isinstance(v, str) or not v or v != v.strip() for v in binding.values()):
                raise DownloadError("configuration")
            key = tuple(binding[k] for k in ("workspace", "product_id", "source_id", "bucket"))
            if key in self._readers:
                raise DownloadError("configuration")
            self._readers[key] = (binding["target_email"], downloader_factory(
                operator_info, operator_project=operator_project,
                target_email=binding["target_email"]))

    @classmethod
    def from_config(cls, config):
        if not isinstance(config, dict) or set(config) != {"operator_credentials", "operator_project", "bindings"}:
            raise DownloadError("configuration")
        return cls(config["operator_credentials"], config["operator_project"], config["bindings"])

    def reference(self, workspace, product_id, source_id, bucket):
        try:
            target, _ = self._readers[(workspace, product_id, source_id, bucket)]
        except KeyError:
            raise DownloadError("configuration") from None
        return {"type": "installtally_managed", "target_email": target}

    def downloader(self, reference, workspace, product_id, source_id, bucket):
        if reference != self.reference(workspace, product_id, source_id, bucket):
            raise DownloadError("configuration")
        return self._readers[(workspace, product_id, source_id, bucket)][1]

    def other_reader(self, kind, reference, workspace, product_id, source_id, bucket):
        """The same bound identity with another kind's read-only permission."""
        if reference != self.reference(workspace, product_id, source_id, bucket):
            raise DownloadError("configuration")
        info, project = self._operator
        return kind.for_managed_reader(info, operator_project=project, target_email=reference["target_email"])
