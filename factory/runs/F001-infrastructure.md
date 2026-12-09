# Infrastructure update
Previous candidate 9bb0054 PR CI 48290642714 and push CI 48290633918 successful by actual GitHub API status. Added HTTPS evidence reader and exclusive local ledger. Reader tests mock HTTP; actual connector reads are separate, not execution of new reader. Ledger is not immutable, crash-atomic or authenticated. No independent approval or merge.
