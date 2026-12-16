# Kit Remote release CI

[Published installers and release notes](https://github.com/kitafrica/kit-remote-release-ci/releases)

The release catalog lists file sizes, SHA-256 digests and customer release notes. An empty asset list denotes a notes-only entry.

The original SHA256SUMS covers the product's full distribution directory. To check the files you downloaded, run `sha256sum --ignore-missing -c SHA256SUMS` from their folder.

A push to main checks the current catalog against the production feed before the archive job can run. The job verifies the downloaded files and GitHub's stored digests before publishing a draft. Each installation checks for updates through its existing Kit Africa URL.

The private application repository calls the Windows candidate workflow at a pinned commit on a trusted code push. Tests, packaging and three-day candidate artifacts run in the private caller. Production promotion follows the product's qualification and signing process.
