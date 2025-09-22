ag and or email people to review the PRs
"""


def main():
    os.makedirs("logs", exist_ok=True)
    file_handler = logging.FileHandler(
        os.path.join("logs", f"{os.path.basename(__file__)}.log")
    )
    file_handler.setLevel(logging.DEBUG)
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    logging.basicConfig(
        level=logging.DEBUG,
        handlers=[file_handler, console_handler],
        format="%(asctime)s : %(levelname)s : %(message)s",
    )

    parser = argparse.ArgumentParser(
        description="Bitbucket script to review potentially archivable repos."
    )
    parser.add_argument(
        "--bitbucket-username",
        type=str,
        help="Bitbucket Username from https://bitbucket.org/account/settings",
        required=True,
    )
    parser.add_argument(
        "--bitbucket-app-password",
        type=str,
        help="Bitbucket App Password from https://bitbucket.org/account/settings/app-passwords",
        required=True,
    )
    args = parser.parse_args()

    requests.packages.urllib3.disable_warnings()

    global BITBUCKET_AUTH
    BITBUCKET_AUTH = (args.bitbucket_username, args.bitbucket_app_password)

    logging.info("Starting")
    selected_users = ["svc-itsecurity", "86400"]
    pull_requests = list_pull_requests_for_user(selected_users, "OPEN")
    logging.info(f"Found {len(pull_requests)} open pull requests for {selected_users}")

    for pull_request in pull_requests:
        repo_slug = pull_request["destination"]["repository"]["full_name"].split("/")[1]
        logging.info(
            f"PR:{pull_request['id']} - {pull_request['links']['html']['href']}"
        )

        pull_request_created_time = (
            datetime.datetime.now()
            - datetime.datetime.fromisoformat(pull_request["created_on"].split("+")[0])
        )

        # Do a self check first to see if reviewers exists on pull request
        pull_request_reviewers = list_pull_request_reviewers(pull_request)
        if pull_request_reviewers is not None and len(pull_request_reviewers) > 0:
            logging.debug(
                f"PR:{pull_request['id']} - Found {len(pull_request_reviewers)} reviewers for {repo_slug} repo"
            )

            # Try to merge PRs if possible
            merged_pull_request = try_merge_pull_request(repo_slu
