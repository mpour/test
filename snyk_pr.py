# Bitbucket API Documentation
# https://developer.atlassian.com/cloud/bitbucket/rest/

import platform
import requests
import json
import os
import logging
import inspect
import argparse
import datetime

BITBUCKET_API = "https://api.bitbucket.org/2.0"
BITBUCKET_WORKSPACE = "86400"
BITBUCKET_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}
PR_FOLLOWUP_FREQUENCY_DAYS = 1
PR_AUTO_DECLINE_TIME = 30
REPORTING_TIMELINE = PR_AUTO_DECLINE_TIME

SSL_VERIFICATION = platform.system() == "Linux"

"""
tag and or email people to review the PRs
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
            merged_pull_request = try_merge_pull_request(repo_slug, pull_request)
            if merged_pull_request is not None:
                logging.info(
                    f"PR:{pull_request['id']} - Merged PR for {repo_slug} repo"
                )
                continue  # PR merged successfully move to next PR

            # Old PR is stale decline PR and delete branch
            if pull_request_created_time.days > PR_AUTO_DECLINE_TIME:
                logging.warning(f"PR:{pull_request['id']} - STALE")
                decline_pull_request_delete_branch(repo_slug, pull_request)
                declined_pull_request = decline_pull_request_delete_branch(
                    repo_slug, pull_request
                )
                if declined_pull_request is not None:
                    logging.info(f"PR:{pull_request['id']} - Declined")
                    continue  # PR declined successfully move to next PR
                else:
                    logging.error(f"PR:{pull_request['id']} - Decline failed")

            # Add daily comments to PRs for followups after PR_FOLLOWUP_FREQUENCY_DAYS+1 days (weekdays only)
            if (
                pull_request_created_time.days >= PR_FOLLOWUP_FREQUENCY_DAYS + 1
                and datetime.datetime.now().weekday() < 5
            ):

                pull_request_comments = list_comments_on_pull_request(
                    repo_slug, pull_request["id"]
                )

                # Check when the last followup comment was made (if any)
                followup_required = False
                if len(pull_request_comments) > 0:
                    last_comment_time = (
                        datetime.datetime.now()
                        - datetime.datetime.fromisoformat(
                            pull_request_comments[-1]["created_on"].split("+")[0]
                        )
                    )
                    if last_comment_time >= datetime.timedelta(
                        days=PR_FOLLOWUP_FREQUENCY_DAYS
                    ):
                        followup_required = True
                    else:
                        logging.warning(
                            f"PR:{pull_request['id']} - Open for {pull_request_created_time.days} days - Last followup comment {pull_request_comments[-1]['created_on'].split('.')[0].replace('T', ' ')}"
                        )

                if len(pull_request_comments) < 1 or followup_required:
                    comment = f"**Action Required!** `PR OPEN FOR {pull_request_created_time.days} DAYS`. Please review (approve/decline) the PR or reach out to Hana H for any concerns. If this repo is longer being used see https://86400.atlassian.net/wiki/x/4wp6fg for steps to archive this repo"
                    pull_request_comment = create_comment_on_a_pull_request(
                        repo_slug, comment, pull_request["id"]
                    )
                    if pull_request_comment is not None:
                        logging.warning(
                            f"PR:{pull_request['id']} - Open for {pull_request_created_time.days} days - Added followup comment"
                        )

        else:
            # Find default reviewers
            default_reviewers = list_default_reviewers(repo_slug)

            if default_reviewers is None or len(default_reviewers) < 1:
                default_reviewers = list_effective_default_reviewers(repo_slug)

            if default_reviewers is None or len(default_reviewers) < 1:
                default_reviewers = get_previous_pull_request_reviewers(repo_slug)

            if default_reviewers is None or len(default_reviewers) < 1:
                default_reviewers = get_users_previous_commits(repo_slug)

            if default_reviewers is not None:
                active_default_reviewers = []
                for default_reviewer in default_reviewers:
                    if is_user_active(default_reviewer):
                        active_default_reviewers.append(default_reviewer)
                default_reviewers = active_default_reviewers
                if len(default_reviewers) > 0:
                    logging.info(
                        f"PR:{pull_request['id']} - Found {len(default_reviewers)} reviewers for {repo_slug} repo"
                    )

                    updated_pull_request = update_pull_request(
                        repo_slug, pull_request["id"], default_reviewers
                    )
                    if updated_pull_request is not None:
                        logging.info(
                            f"PR:{pull_request['id']} - Added {len(updated_pull_request['reviewers'])} reviewers for {repo_slug} repo"
                        )
                else:
                    logging.warning(
                        f"PR:{pull_request['id']} - Found 0 reviewers for {repo_slug} repo"
                    )
            else:
                logging.warning(
                    f"PR:{pull_request['id']} - Found 0 reviewers for {repo_slug} repo"
                )

    # Log stats
    open_pull_requests = 0
    merged_pull_requests = 0
    declined_pull_requests = 0
    for state in ["OPEN", "MERGED", "DECLINED"]:
        pull_requests = list_pull_requests_for_user(selected_users, state)
        for pull_request in pull_requests:
            pull_request_created_time = (
                datetime.datetime.now()
                - datetime.datetime.fromisoformat(
                    pull_request["created_on"].split("+")[0]
                )
            )
            if pull_request_created_time.days <= REPORTING_TIMELINE:
                if pull_request["state"] == "OPEN":
                    open_pull_requests += 1
                    logging.debug(
                        f"{pull_request['state']} - {pull_request['links']['html']['href']}"
                    )
                elif pull_request["state"] == "MERGED":
                    merged_pull_requests += 1
                    logging.debug(
                        f"{pull_request['state']} - {pull_request['links']['html']['href']}"
                    )
                elif pull_request["state"] == "DECLINED":
                    declined_pull_requests += 1
                    logging.debug(
                        f"{pull_request['state']} - {pull_request['links']['html']['href']}"
                    )
    logging.info(
        f"Snyk Open PRs: {open_pull_requests} (Last {REPORTING_TIMELINE} days)"
    )
    logging.info(
        f"Snyk Merged PRs: {merged_pull_requests} (Last {REPORTING_TIMELINE} days)"
    )
    logging.info(
        f"Snyk Declined PRs: {declined_pull_requests} (Last {REPORTING_TIMELINE} days)"
    )
    logging.info(
        f"Snyk Total PRs: {str(open_pull_requests+merged_pull_requests+declined_pull_requests)} (Last {REPORTING_TIMELINE} days)"
    )


def list_pull_requests_for_user(selected_users, state="OPEN"):
    """
    OPEN, MERGED, DECLINED, SUPERSEDED
    """
    logging.debug(inspect.stack()[0][3])

    pull_requsts = []
    for selected_user in selected_users:
        page = 1
        while True:
            url = f"{BITBUCKET_API}/pullrequests/{selected_user}?page={page}&state={state}"
            response = requests.get(
                url,
                headers=BITBUCKET_HEADERS,
                auth=BITBUCKET_AUTH,
                verify=SSL_VERIFICATION,
            )
            if response.status_code == 200:
                response_json = json.loads(response.text)
                if len(response_json["values"]) > 0:
                    pull_requsts += response_json["values"]
                else:
                    break
            else:
                logging.error(response.text + " : " + inspect.stack()[0][3])
                break
            page += 1
    return pull_requsts


def list_effective_default_reviewers(repo_slug):
    logging.debug(inspect.stack()[0][3])

    reviewers = []
    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/effective-default-reviewers"
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        for reviewer in response_json["values"]:
            reviewers.append(reviewer["user"])
        return reviewers
    else:
        logging.error(response.text)
        return None


def list_pull_request_reviewers(pull_request):
    logging.debug(inspect.stack()[0][3])

    url = pull_request["links"]["self"]["href"]
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        return response_json["reviewers"]
    else:
        logging.error(response.text)
        return None


def list_default_reviewers(repo_slug):
    logging.debug(inspect.stack()[0][3])

    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/default-reviewers"
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        return response_json["values"]
    else:
        logging.error(response.text)
        return None


def get_previous_pull_request_reviewers(repo_slug):
    logging.debug(inspect.stack()[0][3])

    reviewers = []
    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests?state=MERGED"
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        merged_prs = response_json["values"]
        for merged_pr in merged_prs:
            url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{merged_pr['id']}"
            response = requests.get(
                url,
                headers=BITBUCKET_HEADERS,
                auth=BITBUCKET_AUTH,
                verify=SSL_VERIFICATION,
            )
            response_json = json.loads(response.text)
            for reviewer in response_json["reviewers"]:
                if reviewer not in reviewers:
                    reviewers.append(reviewer)
        return reviewers
    else:
        logging.error(response.text)
        return None


def get_users_previous_commits(repo_slug):
    logging.debug(inspect.stack()[0][3])

    reviewers = []
    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/commits"
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        for commit in response_json["values"]:
            if (
                "author" in commit
                and "user" in commit["author"]
                and "display_name" in commit["author"]["user"]
                and "Snyk Bot" not in commit["author"]["user"]["display_name"]
                and "svc-itsecurity" not in commit["author"]["user"]["display_name"]
                and commit["author"]["user"] not in reviewers
            ):
                reviewers.append(commit["author"]["user"])
        if len(reviewers) > 0:
            return reviewers
    else:
        logging.error(response.text)
    return None


def is_user_active(user):
    logging.debug(inspect.stack()[0][3])
    url = f"{BITBUCKET_API}/users/{user['account_id']}"
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        return response_json["account_status"] == "active"
    else:
        logging.error(response.text)

    return False


def list_pull_request_activity_log(repo_slug, pull_request_id):
    logging.debug(inspect.stack()[0][3])

    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{pull_request_id}/activity"
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        return response_json["values"]
    else:
        logging.error(response.text)
    return None


def get_a_pull_request(repo_slug, pull_request_id):
    logging.debug(inspect.stack()[0][3])

    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{pull_request_id}"
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        return response_json["values"]
    else:
        logging.error(response.text)
    return None


def update_pull_request(repo_slug, pull_request_id, reviewers):
    logging.debug(inspect.stack()[0][3])

    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{pull_request_id}"
    payload = json.dumps({"reviewers": reviewers})
    response = requests.put(
        url,
        data=payload,
        headers=BITBUCKET_HEADERS,
        auth=BITBUCKET_AUTH,
        verify=SSL_VERIFICATION,
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
        return response_json
    else:
        logging.error(response.text)
    return None


def delete_tasks_pull_request(repo_slug, pull_request):
    logging.debug(inspect.stack()[0][3])

    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{pull_request['id']}/tasks"
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )

    if response.status_code == 200:
        response_json = json.loads(response.text)
        for task in response_json["values"]:
            url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{pull_request['id']}/tasks/{task['id']}"
            response = requests.delete(
                url,
                headers=BITBUCKET_HEADERS,
                auth=BITBUCKET_AUTH,
                verify=SSL_VERIFICATION,
            )
            # if response.status_code == 204:
            #     response_json = json.loads(response.text)
            # else:
            #     logging.error(response.text)


def try_merge_pull_request(repo_slug, pull_request):
    logging.debug(inspect.stack()[0][3])

    # check if anyone has approved the PR
    url = pull_request["links"]["activity"]["href"]
    response = response = requests.get(
        url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
    )
    if response.status_code == 200:
        response_json = json.loads(response.text)
    else:
        logging.error(response.text)
        return None

    # if there's a single approval in PR then try to merge, merge may fail if the checklist isn't completed
    for pull_request_update in response_json["values"]:
        if "approval" in pull_request_update:

            delete_tasks_pull_request(repo_slug, pull_request)

            url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{pull_request['id']}/merge"
            payload = json.dumps(
                {
                    "message": "",
                    "close_source_branch": True,
                    "merge_strategy": "merge_commit",
                }
            )
            response = requests.post(
                url,
                data=payload,
                headers=BITBUCKET_HEADERS,
                auth=BITBUCKET_AUTH,
                verify=SSL_VERIFICATION,
            )
            response_json = json.loads(response.text)
            if response.status_code == 200:
                return response_json
            else:

                merge_error = response_json["error"]["message"]
                if (
                    merge_error
                    == "You can't merge until you resolve all merge conflicts."
                ):
                    logging.info(
                        f"PR:{pull_request['id']} - {response_json['error']['message']}"
                    )
                    declined_pull_request = decline_pull_request_delete_branch(
                        repo_slug, pull_request
                    )
                    if declined_pull_request is not None:
                        logging.info(
                            f"PR:{pull_request['id']} - PR Declined due to merge error"
                        )
                    else:
                        logging.error(
                            f"PR:{pull_request['id']} - PR Decline failed, manually review the PR"
                        )
                elif "failed merge check" in merge_error:
                    continue  # Not an error, merge will fail if the merge checklist isn't completed
                else:
                    logging.warning(
                        f"PR:{pull_request['id']} - {response_json['error']['message']}"
                    )
                return None


def create_comment_on_a_pull_request(repo_slug, comment, pull_request_id):
    logging.debug(inspect.stack()[0][3])

    url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{pull_request_id}/comments"
    payload = json.dumps({"content": {"raw": comment}})
    response = requests.post(
        url,
        data=payload,
        headers=BITBUCKET_HEADERS,
        auth=BITBUCKET_AUTH,
        verify=SSL_VERIFICATION,
    )
    if response.status_code == 201:
        response_json = json.loads(response.text)
        return response_json
    else:
        logging.error(response.text)
        return None


def list_comments_on_pull_request(repo_slug, pull_request_id):
    logging.debug(inspect.stack()[0][3])

    comments = []
    page = 0
    while True:
        page += 1
        url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/pullrequests/{pull_request_id}/comments?page={page}"
        response = requests.get(
            url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
        )
        if response.status_code == 200:
            response_json = json.loads(response.text)
            comments += response_json["values"]
            if "next" not in response_json:
                break
        else:
            logging.error(response.text)
            return None
    return comments


def decline_pull_request_delete_branch(repo_slug, pull_request):
    logging.debug(inspect.stack()[0][3])

    url = pull_request["links"]["decline"]["href"]
    response = requests.post(
        url,
        # headers=BITBUCKET_HEADERS,
        auth=BITBUCKET_AUTH,
        verify=SSL_VERIFICATION,
    )
    if response.status_code == 200:  # Getting 400 bad request
        response_json = json.loads(response.text)

        url = f"{BITBUCKET_API}/repositories/{BITBUCKET_WORKSPACE}/{repo_slug}/refs/branches/{pull_request['source']['branch']['name']}"
        response = requests.delete(
            url, headers=BITBUCKET_HEADERS, auth=BITBUCKET_AUTH, verify=SSL_VERIFICATION
        )
        return response_json
    else:
        logging.error(response.text)
        return None


if __name__ == "__main__":
    main()
